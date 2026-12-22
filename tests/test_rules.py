"""Rule tests for the authoritative Catan engine (``core.game.Game``).

Most tests arrange a small, focused board situation (white-box) and then
perform every action through the public methods / ``handle`` dispatcher so the
actual validation, payment, award, victory and atomicity rules are exercised.
"""

import json
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.algorithms.bfs import bfs, reconstruct_path  # noqa: E402
from core.constants import (  # noqa: E402
    ACTION,
    BANK_START,
    BRICK,
    CARD_PENDING,
    CITIES_PER_PLAYER,
    COST_CARD,
    COST_CITY,
    COST_SETTLEMENT,
    DEV_CARD_SUPPLY,
    DISCARD,
    FINISHED,
    LOBBY,
    ORE,
    PAUSED,
    RESOURCE_COUNT,
    ROBBER,
    ROADS_PER_PLAYER,
    SETTLEMENTS_PER_PLAYER,
    SETUP_FORWARD,
    SETUP_REVERSE,
    TRADE_PENDING,
    WAIT_ROLL,
    WHEAT,
    WIN_POINTS,
    WOOD,
    WOOL,
)
from core.ds.stack import Stack  # noqa: E402
from core.game import Game  # noqa: E402
from core.models import DevCard, GameError  # noqa: E402
from tools.helpers import free_setup_choice  # noqa: E402


class FixedRng:
    """Deterministic dice / choice source for the rules tests."""

    def __init__(self, dice=None, choice_index=0, forbid_choice=False):
        self._dice = list(dice or [])
        self._index = 0
        self.choice_index = choice_index
        self.forbid_choice = forbid_choice

    def randint(self, low, high):
        if self._index >= len(self._dice):
            raise AssertionError("unexpected randint call")
        value = self._dice[self._index]
        self._index += 1
        if not (low <= value <= high):
            raise AssertionError(f"dice value {value} outside [{low}, {high}]")
        return value

    def choice(self, pool):
        if self.forbid_choice:
            raise AssertionError("a card was stolen although nobody was eligible")
        if not pool:
            raise AssertionError("choice from an empty pool")
        return pool[self.choice_index % len(pool)]


class RuleTestBase(unittest.TestCase):
    # ------------------------------------------------------------------ #
    # game / board construction helpers
    # ------------------------------------------------------------------ #
    def make_game(self, num_players=4, seed=7):
        game = Game(num_players, seed=seed)
        for index in range(num_players):
            game.add_player(f"P{index + 1}")
        game.start()
        return game

    def finish_setup(self, game):
        while game.phase in (SETUP_FORWARD, SETUP_REVERSE):
            pid = game.current_player()
            choice = free_setup_choice(game, pid)
            self.assertIsNotNone(choice)
            game.place_initial(pid, choice[0], choice[1])

    def setup_done(self, num_players=4, seed=7):
        game = self.make_game(num_players, seed)
        self.finish_setup(game)
        return game

    def reset_board(self, game):
        """Remove every building / road and reset all per-turn counters."""
        for vertex in game.board.vertices:
            vertex.building = None
        for edge in game.board.edges:
            edge.owner = None
        for player in game.players:
            player.roads_left = ROADS_PER_PLAYER
            player.settlements_left = SETTLEMENTS_PER_PLAYER
            player.cities_left = CITIES_PER_PLAYER
            player.knights_played = 0
            player.dev_cards = []
            player.cards_played_this_turn = 0
            player.deferred_yop = False
        game.board.robber_tile = next(
            tile.id for tile in game.board.tiles if tile.type == "desert")
        game.road_lengths = {player.id: 0 for player in game.players}
        game.awards = {"longest_road": None, "largest_army": None}
        game.pending_card = None
        game.pending_deferred = False
        game.free_roads_left = 0
        game.pending_trade = None
        game.discard_pending = {}
        game.dice = None

    def clear_resources(self, game):
        for player in game.players:
            player.resources[:] = [0] * RESOURCE_COUNT
        game.bank[:] = [BANK_START] * RESOURCE_COUNT

    def give(self, game, pid, amounts):
        """Move resources from the bank to a player (keeps the invariant)."""
        for resource, amount in amounts.items():
            self.assertGreaterEqual(game.bank[resource], amount)
            game.bank[resource] -= amount
            game.players[pid].resources[resource] += amount

    def set_bank(self, game, target, sink):
        """Set the bank to ``target`` by moving cards to/from ``sink``."""
        for resource in range(RESOURCE_COUNT):
            difference = target[resource] - game.bank[resource]
            if difference > 0:
                self.assertGreaterEqual(
                    game.players[sink].resources[resource], difference)
                game.players[sink].resources[resource] -= difference
            elif difference < 0:
                game.players[sink].resources[resource] += -difference
            game.bank[resource] = target[resource]
        self.assertInvariant(game)

    def set_deck(self, game, *cards_top_first):
        deck = Stack(len(cards_top_first) + 2)
        for card in reversed(cards_top_first):
            deck.push(card)
        game.dev_deck = deck

    def enter_action(self, game, pid=0):
        game.phase = ACTION
        game.current_index = game.turn_order.index(pid)
        self.assertEqual(game.current_player(), pid)
        return pid

    def clean_action(self, seed=7, num_players=4):
        game = self.setup_done(num_players, seed)
        self.reset_board(game)
        self.clear_resources(game)
        game.turn_order = list(range(num_players))
        self.enter_action(game, 0)
        return game

    def place_vp_buildings(self, game, pid, settlements, cities, avoid=()):
        """Directly place buildings worth public victory points."""
        avoid = set(avoid)
        needed = settlements + cities
        chosen = []
        for vertex in game.board.vertices:
            if len(chosen) == needed:
                break
            if vertex.id in avoid or vertex.building is not None:
                continue
            chosen.append(vertex.id)
        self.assertEqual(len(chosen), needed)
        for vid in chosen[:cities]:
            game.board.vertices[vid].building = {"type": "city", "owner": pid}
        for vid in chosen[cities:]:
            game.board.vertices[vid].building = {"type": "settlement", "owner": pid}
        player = game.players[pid]
        player.cities_left -= cities
        player.settlements_left -= settlements

    # ------------------------------------------------------------------ #
    # small board helpers
    # ------------------------------------------------------------------ #
    def setup_demand(self, game, vid):
        demand = [0] * RESOURCE_COUNT
        for tile_id in game.board.vertices[vid].tiles:
            tile = game.board.tiles[tile_id]
            if tile.resource is not None:
                demand[tile.resource] += 1
        return demand

    def expected_production(self, game, number):
        gains = {player.id: [0] * RESOURCE_COUNT for player in game.players}
        for tile in game.board.tiles:
            if tile.id == game.board.robber_tile:
                continue
            if tile.number != number or tile.resource is None:
                continue
            for vid in tile.vertices:
                building = game.board.vertices[vid].building
                if building is None:
                    continue
                amount = 1 if building["type"] == "settlement" else 2
                gains[building["owner"]][tile.resource] += amount
        return gains

    def pick_tile_pair(self, game):
        """Two tiles with the same number but different resources."""
        for number in range(3, 12):
            if number == 7:
                continue
            tiles = [tile for tile in game.board.tiles if tile.number == number]
            if len(tiles) == 2:
                first, second = tiles
                if first.resource != second.resource:
                    return number, first, second
        # extremely unlikely fallback: force distinct resources on a real pair
        for number in range(3, 12):
            if number == 7:
                continue
            tiles = [tile for tile in game.board.tiles if tile.number == number]
            if len(tiles) == 2:
                first, second = tiles
                second.resource = (first.resource + 1) % RESOURCE_COUNT
                return number, first, second
        raise AssertionError("the board has no pair of equal numbered tiles")

    def simple_path(self, game, length, blocked_vertices=frozenset()):
        """Return ``length`` connected edge ids forming a simple path."""
        board = game.board
        blocked = set(blocked_vertices)

        def dfs(vertex, path, edges):
            if len(edges) == length:
                return list(edges)
            for eid in board.vertices[vertex].edges:
                edge = board.edges[eid]
                other = edge.b if edge.a == vertex else edge.a
                if other in path or other in blocked:
                    continue
                found = dfs(other, path + [other], edges + [eid])
                if found is not None:
                    return found
            return None

        for start in range(len(board.vertices)):
            if start in blocked:
                continue
            found = dfs(start, [start], [])
            if found is not None:
                return found
        return None

    def path_vertices(self, game, edge_ids):
        board = game.board
        vertices = []
        for eid in edge_ids:
            edge = board.edges[eid]
            if not vertices:
                vertices = [edge.a, edge.b]
            else:
                last = vertices[-1]
                vertices.append(edge.b if edge.a == last else edge.a)
        return vertices

    def set_edges(self, game, edge_ids, owner):
        for eid in edge_ids:
            game.board.edges[eid].owner = owner

    def simple_path_between(self, game, src, dst, length,
                            avoid_edges=frozenset()):
        board = game.board
        avoid = set(avoid_edges)

        def dfs(vertex, path, edges):
            if len(edges) == length:
                return list(edges) if vertex == dst else None
            if vertex == dst:
                return None
            for eid in board.vertices[vertex].edges:
                if eid in avoid:
                    continue
                edge = board.edges[eid]
                other = edge.b if edge.a == vertex else edge.a
                if other in path:
                    continue
                found = dfs(other, path + [other], edges + [eid])
                if found is not None:
                    return found
            return None

        return dfs(src, [src], [])

    # ------------------------------------------------------------------ #
    # assertions
    # ------------------------------------------------------------------ #
    def assertInvariant(self, game):
        totals = [
            game.bank[resource]
            + sum(player.resources[resource] for player in game.players)
            for resource in range(RESOURCE_COUNT)
        ]
        self.assertEqual(totals, [BANK_START] * RESOURCE_COUNT)
        self.assertTrue(all(amount >= 0 for amount in game.bank))

    def assertGameError(self, code, function, *args, **kwargs):
        with self.assertRaises(GameError) as context:
            function(*args, **kwargs)
        self.assertEqual(context.exception.code, code, str(context.exception))
        return context.exception

    def expect_error(self, game, pid, message_type, payload, code):
        version = game.version
        size = game.events.size()
        sequence = game.event_seq
        ok, result = game.handle(pid, message_type, payload)
        self.assertFalse(ok, result)
        self.assertEqual(result["error"]["code"], code, result)
        self.assertEqual(result["version"], version)
        self.assertEqual(game.version, version)
        self.assertEqual(game.events.size(), size)
        self.assertEqual(game.event_seq, sequence)
        return result


# ====================================================================== #
# setup phase
# ====================================================================== #
class SetupPhaseTests(RuleTestBase):
    def test_invalid_player_count(self):
        for count in (0, 1, 2, 5):
            with self.assertRaises(ValueError):
                Game(count)

    def test_lobby_rules_and_start(self):
        game = Game(4, seed=1)
        self.assertEqual(game.phase, LOBBY)
        player = game.add_player("  Ali  ")
        self.assertEqual(player.name, "Ali")
        self.assertGameError("DUPLICATE_NAME", game.add_player, "Ali")
        game.add_player("Sara")
        game.add_player("Reza")
        self.assertGameError("NOT_ENOUGH_PLAYERS", game.start)
        game.add_player("Mina")
        game.start()
        self.assertEqual(game.phase, SETUP_FORWARD)
        self.assertGameError("GAME_ALREADY_STARTED", game.add_player, "Extra")
        self.assertEqual(sorted(game.turn_order), [0, 1, 2, 3])
        self.assertEqual(game.current_player(), game.turn_order[0])
        self.assertEqual(game.dev_deck.size(), 25)
        self.assertEqual(game.turn_no, 0)

    def test_snake_order_pieces_and_second_placement_resources(self):
        game = self.make_game(4, seed=11)
        order = list(game.turn_order)
        expected_sequence = order + list(reversed(order))
        actual_sequence = []
        bank = [BANK_START] * RESOURCE_COUNT
        expected_gains = {pid: [0] * RESOURCE_COUNT for pid in range(4)}

        for index, expected_pid in enumerate(expected_sequence):
            expected_phase = SETUP_FORWARD if index < 4 else SETUP_REVERSE
            self.assertEqual(game.phase, expected_phase)
            self.assertEqual(game.current_player(), expected_pid)
            pid = game.current_player()
            actual_sequence.append(pid)

            wrong = next(p.id for p in game.players if p.id != pid)
            wrong_choice = free_setup_choice(game, wrong)
            self.assertIsNotNone(wrong_choice)
            self.assertGameError("NOT_YOUR_TURN", game.place_initial,
                                 wrong, wrong_choice[0], wrong_choice[1])

            choice = free_setup_choice(game, pid)
            self.assertIsNotNone(choice)
            vid, eid = choice
            before = list(game.players[pid].resources)
            demand = self.setup_demand(game, vid)
            gain = [0] * RESOURCE_COUNT
            if index >= 4:
                for resource in range(RESOURCE_COUNT):
                    if demand[resource] and bank[resource] >= demand[resource]:
                        bank[resource] -= demand[resource]
                        gain[resource] = demand[resource]
            game.place_initial(pid, vid, eid)
            after = game.players[pid].resources
            self.assertEqual(
                [after[r] - before[r] for r in range(RESOURCE_COUNT)], gain)
            for resource in range(RESOURCE_COUNT):
                expected_gains[pid][resource] += gain[resource]
            self.assertInvariant(game)
            self.assertEqual(game.bank, bank)

        self.assertEqual(actual_sequence, expected_sequence)
        self.assertEqual(game.phase, WAIT_ROLL)
        self.assertEqual(game.turn_no, 1)
        self.assertEqual(game.current_player(), order[0])
        for player in game.players:
            self.assertEqual(player.resources, expected_gains[player.id])
            self.assertEqual(player.roads_left, ROADS_PER_PLAYER - 2)
            self.assertEqual(player.settlements_left, SETTLEMENTS_PER_PLAYER - 2)
            self.assertEqual(player.cities_left, CITIES_PER_PLAYER)
        self.assertEqual(
            sum(1 for v in game.board.vertices if v.building), 8)
        self.assertEqual(
            sum(1 for e in game.board.edges if e.owner is not None), 8)

    def test_initial_placement_validation(self):
        game = self.make_game(4, seed=3)
        order = list(game.turn_order)
        first, second = order[0], order[1]
        board = game.board
        vertex = board.vertices[0]

        self.assertGameError("INVALID_VERTEX", game.place_initial,
                             first, -1, vertex.edges[0])
        self.assertGameError("INVALID_VERTEX", game.place_initial,
                             first, 999, vertex.edges[0])
        self.assertGameError("INVALID_EDGE", game.place_initial,
                             first, 0, -1)
        self.assertGameError("INVALID_EDGE", game.place_initial,
                             first, 0, 999)
        far_edge = next(e.id for e in board.edges if 0 not in (e.a, e.b))
        self.assertGameError("EDGE_NOT_ADJACENT", game.place_initial,
                             first, 0, far_edge)
        self.expect_error(game, first, "PLACE_INITIAL",
                          {"vertexId": 0, "edgeId": far_edge},
                          "EDGE_NOT_ADJACENT")
        self.expect_error(game, first, "PLACE_INITIAL",
                          {"vertexId": "abc", "edgeId": 0}, "INVALID_PAYLOAD")

        eid = vertex.edges[0]
        game.place_initial(first, 0, eid)
        version = game.version
        neighbour = board.vertices[0].neighbors[0]
        free_edge = next(e.id for e in board.edges if e.owner is None)
        self.assertGameError("VERTEX_OCCUPIED", game.place_initial,
                             second, 0, free_edge)
        self.assertGameError("VERTEX_OCCUPIED", game.place_initial,
                             second, neighbour, board.vertices[neighbour].edges[0])
        far_vertex = next(
            v.id for v in board.vertices
            if v.id != 0 and v.id not in board.vertices[0].neighbors)
        self.assertGameError("EDGE_OCCUPIED", game.place_initial,
                             second, far_vertex, eid)
        other_free_edge = next(
            e.id for e in board.edges
            if e.owner is None and far_vertex not in (e.a, e.b))
        self.assertGameError("EDGE_NOT_ADJACENT", game.place_initial,
                             second, far_vertex, other_free_edge)
        self.assertEqual(game.version, version)

    def test_setup_reverse_bank_shortage_blocks_the_whole_resource(self):
        game = self.make_game(4, seed=5)
        game.phase = SETUP_REVERSE
        game.current_index = 0
        game.turn_no = 0
        actor = game.current_player()
        sink = (actor + 1) % 4

        target = None
        for vertex in game.board.vertices:
            demand = self.setup_demand(game, vertex.id)
            resources = [r for r in range(RESOURCE_COUNT) if demand[r] > 0]
            if resources:
                target = (vertex.id, demand, resources[0])
                break
        self.assertIsNotNone(target)
        vid, demand, short_resource = target

        bank_target = [BANK_START] * RESOURCE_COUNT
        bank_target[short_resource] = demand[short_resource] - 1
        self.set_bank(game, bank_target, sink)

        game.place_initial(actor, vid, game.board.vertices[vid].edges[0])
        expected = [0] * RESOURCE_COUNT
        for resource in range(RESOURCE_COUNT):
            if resource != short_resource:
                expected[resource] = demand[resource]
        self.assertEqual(game.players[actor].resources, expected)

        expected_bank = list(bank_target)
        for resource in range(RESOURCE_COUNT):
            if resource != short_resource:
                expected_bank[resource] -= demand[resource]
        self.assertEqual(game.bank, expected_bank)
        self.assertInvariant(game)

        events = [event for event in game.events if event["type"] == "SETUP_RESOURCES"]
        self.assertEqual(len(events), 1)
        self.assertFalse(events[0]["public"])
        self.assertEqual(events[0]["recipients"], [actor])
        self.assertEqual(events[0]["data"]["resources"],
                         {r: expected[r] for r in range(RESOURCE_COUNT) if expected[r]})


# ====================================================================== #
# dice and production
# ====================================================================== #
class DiceAndProductionTests(RuleTestBase):
    def test_roll_dice_and_turn_flow(self):
        game = self.setup_done(4, seed=7)
        self.reset_board(game)
        self.clear_resources(game)
        game.turn_order = [0, 1, 2, 3]
        game.current_index = 0
        game.phase = WAIT_ROLL

        self.assertGameError("NOT_YOUR_TURN", game.roll_dice, 1)
        game.rng = FixedRng([2, 3])
        ok, result = game.handle(0, "ROLL_DICE", {})
        self.assertTrue(ok)
        self.assertEqual(game.dice, {"d1": 2, "d2": 3, "total": 5})
        self.assertEqual(result["data"]["total"], 5)
        self.assertEqual(game.phase, ACTION)
        self.assertGameError("WRONG_PHASE", game.roll_dice, 0)
        self.assertGameError("NOT_YOUR_TURN", game.end_turn, 1)

        ok, result = game.handle(0, "END_TURN", {})
        self.assertTrue(ok)
        self.assertEqual(game.current_player(), 1)
        self.assertEqual(game.turn_no, 2)
        self.assertEqual(game.phase, WAIT_ROLL)
        self.assertIsNone(game.dice)

    def test_dice_production_settlement_city_and_bank(self):
        game = self.setup_done(4, seed=7)
        self.reset_board(game)
        self.clear_resources(game)
        game.turn_order = [0, 1, 2, 3]
        game.current_index = 0
        game.phase = WAIT_ROLL

        number, tile_a, tile_b = self.pick_tile_pair(game)
        a_only = [v for v in tile_a.vertices if v not in tile_b.vertices]
        b_only = [v for v in tile_b.vertices if v not in tile_a.vertices]
        self.assertGreaterEqual(len(a_only), 2)
        self.assertGreaterEqual(len(b_only), 1)
        game.board.vertices[a_only[0]].building = {"type": "settlement", "owner": 0}
        game.board.vertices[a_only[1]].building = {"type": "city", "owner": 1}
        game.board.vertices[b_only[0]].building = {"type": "settlement", "owner": 2}

        first = min(6, number - 1)
        second = number - first
        game.rng = FixedRng([first, second])
        ok, result = game.handle(0, "ROLL_DICE", {})
        self.assertTrue(ok)
        self.assertEqual(game.phase, ACTION)
        self.assertEqual(game.players[0].resources[tile_a.resource], 1)
        self.assertEqual(game.players[1].resources[tile_a.resource], 2)
        self.assertEqual(game.players[2].resources[tile_b.resource], 1)
        expected = self.expected_production(game, number)
        for pid in range(4):
            self.assertEqual(game.players[pid].resources, expected[pid])
        for resource in range(RESOURCE_COUNT):
            total = sum(expected[pid][resource] for pid in range(4))
            self.assertEqual(game.bank[resource], BANK_START - total)
        self.assertInvariant(game)

        # the robber stops production on its tile only
        game.board.robber_tile = tile_a.id
        self.clear_resources(game)
        game.phase = WAIT_ROLL
        game.rng = FixedRng([first, second])
        ok, result = game.handle(0, "ROLL_DICE", {})
        self.assertTrue(ok)
        self.assertEqual(game.players[0].resources, [0] * RESOURCE_COUNT)
        self.assertEqual(game.players[1].resources, [0] * RESOURCE_COUNT)
        self.assertEqual(game.players[2].resources[tile_b.resource], 1)
        self.assertEqual(game.players[2].resources[tile_a.resource], 0)
        expected = self.expected_production(game, number)
        for pid in range(4):
            self.assertEqual(game.players[pid].resources, expected[pid])
        self.assertInvariant(game)

    def test_bank_shortage_blocks_whole_resource_but_not_others(self):
        game = self.setup_done(4, seed=7)
        self.reset_board(game)
        self.clear_resources(game)
        game.turn_order = [0, 1, 2, 3]
        game.current_index = 0
        game.phase = WAIT_ROLL

        number, tile_a, tile_b = self.pick_tile_pair(game)
        a_only = [v for v in tile_a.vertices if v not in tile_b.vertices]
        b_only = [v for v in tile_b.vertices if v not in tile_a.vertices]
        game.board.vertices[a_only[0]].building = {"type": "city", "owner": 0}
        game.board.vertices[a_only[1]].building = {"type": "settlement", "owner": 1}
        game.board.vertices[b_only[0]].building = {"type": "settlement", "owner": 2}

        first = min(6, number - 1)
        second = number - first
        target = [BANK_START] * RESOURCE_COUNT
        target[tile_a.resource] = 2       # demand is 3
        self.set_bank(game, target, 3)

        game.rng = FixedRng([first, second])
        ok, result = game.handle(0, "ROLL_DICE", {})
        self.assertTrue(ok)
        self.assertEqual(game.players[0].resources, [0] * RESOURCE_COUNT)
        self.assertEqual(game.players[1].resources, [0] * RESOURCE_COUNT)
        expected = [0] * RESOURCE_COUNT
        expected[tile_b.resource] = 1
        self.assertEqual(game.players[2].resources, expected)
        self.assertEqual(game.bank[tile_a.resource], 2)
        self.assertEqual(game.bank[tile_b.resource], BANK_START - 1)
        self.assertInvariant(game)

        shortages = [e for e in result["events"] if e["type"] == "BANK_SHORTAGE"]
        self.assertEqual(len(shortages), 1)
        self.assertEqual(shortages[0]["data"]["resources"], [tile_a.resource])
        production = [e for e in result["events"] if e["type"] == "PRODUCTION"]
        self.assertEqual(len(production), 1)
        self.assertFalse(production[0]["public"])
        self.assertEqual(production[0]["recipients"], [2])

        # exactly enough bank stock pays everybody
        self.reset_board(game)
        self.clear_resources(game)
        game.phase = WAIT_ROLL
        game.board.vertices[a_only[0]].building = {"type": "city", "owner": 0}
        game.board.vertices[a_only[1]].building = {"type": "settlement", "owner": 1}
        game.board.vertices[b_only[0]].building = {"type": "settlement", "owner": 2}
        target = [BANK_START] * RESOURCE_COUNT
        target[tile_a.resource] = 3
        self.set_bank(game, target, 3)
        game.rng = FixedRng([first, second])
        ok, result = game.handle(0, "ROLL_DICE", {})
        self.assertTrue(ok)
        self.assertEqual(game.players[0].resources[tile_a.resource], 2)
        self.assertEqual(game.players[1].resources[tile_a.resource], 1)
        self.assertEqual(game.players[2].resources[tile_b.resource], 1)
        self.assertEqual(game.bank[tile_a.resource], 0)
        self.assertInvariant(game)


# ====================================================================== #
# discard and robber
# ====================================================================== #
class DiscardAndRobberTests(RuleTestBase):
    def test_seven_without_discard_enters_robber_phase(self):
        game = self.setup_done(4, seed=7)
        self.reset_board(game)
        self.clear_resources(game)
        game.turn_order = [0, 1, 2, 3]
        game.current_index = 0
        game.phase = WAIT_ROLL
        self.give(game, 0, {WOOD: 2, BRICK: 2, WHEAT: 1, WOOL: 1, ORE: 1})
        self.give(game, 1, {WOOD: 3, ORE: 4})
        game.rng = FixedRng([1, 6])
        ok, result = game.handle(0, "ROLL_DICE", {})
        self.assertTrue(ok)
        self.assertEqual(game.phase, ROBBER)
        self.assertEqual(game.discard_pending, {})
        self.assertEqual(game.players[0].resource_total(), 7)
        self.assertEqual(game.players[1].resource_total(), 7)
        self.assertIn("ROBBER_PHASE", [e["type"] for e in result["events"]])
        self.assertGameError("WRONG_PHASE", game.roll_dice, 0)

    def test_discard_flow_out_of_turn_and_validation(self):
        game = self.setup_done(4, seed=7)
        self.reset_board(game)
        self.clear_resources(game)
        game.turn_order = [0, 1, 2, 3]
        game.current_index = 0
        game.phase = WAIT_ROLL
        self.give(game, 0, {WOOD: 3, BRICK: 3, WHEAT: 3})        # 9 cards
        self.give(game, 1, {WOOL: 3, ORE: 5})                    # 8 cards
        self.give(game, 2, {WOOD: 2, BRICK: 1, WHEAT: 2, WOOL: 2})  # 7 cards
        game.rng = FixedRng([3, 4])
        ok, result = game.handle(0, "ROLL_DICE", {})
        self.assertTrue(ok)
        self.assertEqual(game.phase, DISCARD)
        self.assertEqual(game.discard_pending, {0: 4, 1: 4})
        self.assertInvariant(game)

        self.assertGameError("NOT_DISCARDING", game.discard, 2, [1, 0, 0, 0, 0])

        # discarding is allowed out of turn
        ok, result = game.handle(1, "DISCARD", {"resources": [0, 0, 0, 1, 3]})
        self.assertTrue(ok)
        self.assertEqual(game.players[1].resources, [0, 0, 0, 2, 2])
        self.assertEqual(game.discard_pending, {0: 4})
        self.assertEqual(game.phase, DISCARD)
        self.assertInvariant(game)

        # wrong amount / too many cards / negative / malformed
        self.expect_error(game, 0, "DISCARD",
                          {"resources": [1, 1, 1, 0, 0]}, "INVALID_DISCARD")
        self.expect_error(game, 0, "DISCARD",
                          {"resources": [0, 0, 4, 0, 0]}, "INVALID_DISCARD")
        self.expect_error(game, 0, "DISCARD",
                          {"resources": [-1, 2, 2, 1, 0]}, "INVALID_PAYLOAD")
        self.expect_error(game, 0, "DISCARD",
                          {"resources": [1, 2, 3]}, "INVALID_PAYLOAD")
        self.expect_error(game, 0, "DISCARD",
                          {"resources": "bad"}, "INVALID_PAYLOAD")
        self.assertEqual(game.players[0].resources, [3, 3, 3, 0, 0])
        self.assertEqual(game.discard_pending, {0: 4})
        self.assertInvariant(game)

        # no other operation is allowed while discards are pending
        self.assertGameError("WRONG_PHASE", game.end_turn, 0)
        self.assertGameError("WRONG_PHASE", game.build_settlement, 0, 0)
        self.assertGameError("WRONG_PHASE", game.propose_trade,
                             0, 1, [1, 0, 0, 0, 0], [1, 0, 0, 0, 0])

        ok, result = game.handle(0, "DISCARD", {"resources": [2, 1, 1, 0, 0]})
        self.assertTrue(ok)
        self.assertEqual(game.players[0].resources, [1, 2, 2, 0, 0])
        self.assertEqual(game.discard_pending, {})
        self.assertEqual(game.phase, ROBBER)
        self.assertIn("ROBBER_PHASE", [e["type"] for e in result["events"]])
        self.assertInvariant(game)

        # move the robber to an empty tile: nobody is eligible
        game.rng = FixedRng(forbid_choice=True)
        tile_id = next(t.id for t in game.board.tiles
                       if t.id != game.board.robber_tile)
        ok, result = game.handle(0, "MOVE_ROBBER", {"tileId": tile_id})
        self.assertTrue(ok)
        self.assertEqual(game.board.robber_tile, tile_id)
        self.assertEqual(game.phase, ACTION)
        self.assertNotIn("STEAL", [e["type"] for e in result["events"]])

        ok, result = game.handle(0, "END_TURN", {})
        self.assertTrue(ok)
        self.assertEqual(game.current_player(), 1)
        self.assertEqual(game.turn_no, 2)
        self.assertEqual(game.phase, WAIT_ROLL)

    def test_robber_victim_selection_and_steal_privacy(self):
        game = self.setup_done(4, seed=37)
        self.reset_board(game)
        self.clear_resources(game)
        self.enter_action(game, 0)
        board = game.board
        tile = next(t for t in board.tiles if t.id != board.robber_tile)
        board.vertices[tile.vertices[0]].building = {"type": "settlement", "owner": 1}
        board.vertices[tile.vertices[1]].building = {"type": "settlement", "owner": 3}
        self.give(game, 1, {WOOD: 2, ORE: 1})
        game.phase = ROBBER
        old_robber = board.robber_tile

        self.expect_error(game, 0, "MOVE_ROBBER",
                          {"tileId": tile.id}, "VICTIM_REQUIRED")
        self.assertEqual(board.robber_tile, old_robber)
        self.expect_error(game, 0, "MOVE_ROBBER",
                          {"tileId": tile.id, "victimId": 0}, "INVALID_VICTIM")
        self.expect_error(game, 0, "MOVE_ROBBER",
                          {"tileId": tile.id, "victimId": 2}, "INVALID_VICTIM")
        self.expect_error(game, 0, "MOVE_ROBBER",
                          {"tileId": tile.id, "victimId": 3}, "INVALID_VICTIM")
        self.expect_error(game, 0, "MOVE_ROBBER",
                          {"tileId": tile.id, "victimId": 99}, "INVALID_VICTIM")
        self.expect_error(game, 0, "MOVE_ROBBER",
                          {"tileId": old_robber, "victimId": 1},
                          "ROBBER_SAME_TILE")
        self.expect_error(game, 0, "MOVE_ROBBER",
                          {"tileId": 999, "victimId": 1}, "INVALID_TILE")

        game.rng = FixedRng(choice_index=2)  # pool = [wood, wood, ore]
        ok, result = game.handle(0, "MOVE_ROBBER",
                                 {"tileId": tile.id, "victimId": 1})
        self.assertTrue(ok)
        self.assertEqual(game.players[1].resources, [2, 0, 0, 0, 0])
        self.assertEqual(game.players[0].resources, [0, 0, 0, 0, 1])
        self.assertEqual(board.robber_tile, tile.id)
        self.assertEqual(game.phase, ACTION)
        self.assertInvariant(game)

        events = result["events"]
        steal = next(e for e in events if e["type"] == "STEAL")
        detail = next(e for e in events if e["type"] == "STEAL_DETAIL")
        self.assertTrue(steal["public"])
        self.assertEqual(steal["data"], {"victim": 1})
        self.assertFalse(detail["public"])
        self.assertEqual(detail["recipients"], [0, 1])
        self.assertEqual(detail["data"], {"resource": ORE})

        # nobody eligible on the next tile -> no victim id is required
        clean_tile = next(
            t for t in board.tiles
            if t.id not in (tile.id, board.robber_tile)
            and not any(board.vertices[v].building for v in t.vertices))
        game.phase = ROBBER
        game.rng = FixedRng(forbid_choice=True)
        before_0 = list(game.players[0].resources)
        before_1 = list(game.players[1].resources)
        ok, result = game.handle(0, "MOVE_ROBBER", {"tileId": clean_tile.id})
        self.assertTrue(ok)
        self.assertEqual(board.robber_tile, clean_tile.id)
        self.assertEqual(game.players[0].resources, before_0)
        self.assertEqual(game.players[1].resources, before_1)
        self.assertNotIn("STEAL", [e["type"] for e in result["events"]])


# ====================================================================== #
# roads, settlements and cities
# ====================================================================== #
class BuildingTests(RuleTestBase):
    def test_road_weights_costs_and_connection(self):
        for weight in (1, 2, 3):
            with self.subTest(weight=weight):
                game = self.clean_action(seed=17)
                edge = next(e for e in game.board.edges if e.weight == weight)
                game.board.vertices[edge.a].building = {"type": "settlement", "owner": 0}
                self.give(game, 0, {WOOD: weight, BRICK: weight})
                ok, result = game.handle(0, "BUILD_ROAD", {"edgeId": edge.id})
                self.assertTrue(ok)
                self.assertEqual(game.board.edges[edge.id].owner, 0)
                self.assertEqual(game.players[0].resources, [0] * RESOURCE_COUNT)
                self.assertEqual(game.bank[WOOD], BANK_START)
                self.assertEqual(game.bank[BRICK], BANK_START)
                self.assertEqual(game.players[0].roads_left, ROADS_PER_PLAYER - 1)
                self.assertInvariant(game)
                event = next(e for e in result["events"] if e["type"] == "BUILD_ROAD")
                self.assertEqual(event["data"], {"edge": edge.id, "free": False})

    def test_road_building_atomicity_and_validation(self):
        game = self.clean_action(seed=17)
        edge = next(e for e in game.board.edges if e.weight == 3)
        game.board.vertices[edge.a].building = {"type": "settlement", "owner": 0}
        self.give(game, 0, {WOOD: 3, BRICK: 2})
        version = game.version

        self.expect_error(game, 0, "BUILD_ROAD",
                          {"edgeId": edge.id}, "INSUFFICIENT_RESOURCES")
        self.assertEqual(game.players[0].resources, [3, 2, 0, 0, 0])
        self.assertEqual(game.bank, [2, 3, 5, 5, 5])
        self.assertIsNone(game.board.edges[edge.id].owner)
        self.assertEqual(game.players[0].roads_left, ROADS_PER_PLAYER)
        self.assertEqual(game.version, version)
        self.assertInvariant(game)

        self.expect_error(game, 0, "BUILD_ROAD", {"edgeId": -1}, "INVALID_EDGE")
        self.expect_error(game, 0, "BUILD_ROAD", {"edgeId": 999}, "INVALID_EDGE")
        self.expect_error(game, 0, "BUILD_ROAD", {}, "INVALID_PAYLOAD")

        far = next(
            e for e in game.board.edges
            if e.id != edge.id
            and game.board.vertices[e.a].building is None
            and game.board.vertices[e.b].building is None)
        before = list(game.players[0].resources)
        self.expect_error(game, 0, "BUILD_ROAD",
                          {"edgeId": far.id}, "NOT_CONNECTED")
        self.assertEqual(game.players[0].resources, before)
        self.assertIsNone(game.board.edges[far.id].owner)

        occupied = next(
            e for e in game.board.edges
            if e.id != edge.id and edge.a in (e.a, e.b))
        game.board.edges[occupied.id].owner = 1
        self.expect_error(game, 0, "BUILD_ROAD",
                          {"edgeId": occupied.id}, "EDGE_OCCUPIED")

        game.players[0].roads_left = 0
        self.expect_error(game, 0, "BUILD_ROAD",
                          {"edgeId": edge.id}, "NO_PIECES")
        self.assertIsNone(game.board.edges[edge.id].owner)
        self.assertEqual(game.players[0].resources, before)
        game.players[0].roads_left = ROADS_PER_PLAYER

        self.expect_error(game, 1, "BUILD_ROAD",
                          {"edgeId": edge.id}, "NOT_YOUR_TURN")
        game.phase = WAIT_ROLL
        self.expect_error(game, 0, "BUILD_ROAD",
                          {"edgeId": edge.id}, "WRONG_PHASE")

    def test_road_cannot_connect_through_opponent_building_vertex(self):
        game = self.clean_action(seed=19)
        board = game.board
        vertex = next(v for v in board.vertices if len(v.edges) == 3)
        edge_one, edge_two, _ = [board.edges[eid] for eid in vertex.edges]
        other_two = edge_two.b if edge_two.a == vertex.id else edge_two.a
        board.vertices[vertex.id].building = {"type": "settlement", "owner": 1}
        board.edges[edge_one.id].owner = 0
        self.give(game, 0, {WOOD: 3, BRICK: 3})
        before = list(game.players[0].resources)

        # the blocked side may not be used, and the other side has no network
        self.expect_error(game, 0, "BUILD_ROAD",
                          {"edgeId": edge_two.id}, "NOT_CONNECTED")
        self.assertEqual(game.players[0].resources, before)
        self.assertIsNone(board.edges[edge_two.id].owner)

        # build a road touching the other endpoint: now the edge is legal
        support = next(
            board.edges[eid] for eid in board.vertices[other_two].edges
            if eid != edge_two.id)
        support.owner = 0
        cost = edge_two.weight
        ok, result = game.handle(0, "BUILD_ROAD", {"edgeId": edge_two.id})
        self.assertTrue(ok)
        self.assertEqual(board.edges[edge_two.id].owner, 0)
        self.assertEqual(game.players[0].resources[WOOD], 3 - cost)
        self.assertEqual(game.players[0].resources[BRICK], 3 - cost)
        self.assertInvariant(game)

    def test_build_settlement_rules_and_atomic_failure(self):
        game = self.clean_action(seed=21)
        board = game.board
        road = board.edges[0]
        board.edges[road.id].owner = 0
        first, second = road.a, road.b

        far = next(
            v.id for v in board.vertices
            if v.id not in (first, second)
            and all(board.edges[eid].owner != 0 for eid in v.edges))
        self.give(game, 0, {WOOD: 1, BRICK: 1, WHEAT: 1, WOOL: 1})
        before = list(game.players[0].resources)
        self.expect_error(game, 0, "BUILD_SETTLEMENT",
                          {"vertexId": far}, "NOT_CONNECTED")
        self.assertEqual(game.players[0].resources, before)
        self.assertIsNone(board.vertices[far].building)

        # distance rule: a neighbour building blocks the vertex
        neighbour = next(v for v in board.vertices[first].neighbors if v != second)
        board.vertices[neighbour].building = {"type": "settlement", "owner": 1}
        self.expect_error(game, 0, "BUILD_SETTLEMENT",
                          {"vertexId": first}, "VERTEX_OCCUPIED")
        self.assertEqual(game.players[0].resources, before)
        board.vertices[neighbour].building = None

        board.vertices[first].building = {"type": "settlement", "owner": 1}
        self.expect_error(game, 0, "BUILD_SETTLEMENT",
                          {"vertexId": first}, "VERTEX_OCCUPIED")
        board.vertices[first].building = None
        self.expect_error(game, 0, "BUILD_SETTLEMENT",
                          {"vertexId": -1}, "INVALID_VERTEX")

        game.players[0].settlements_left = 0
        self.expect_error(game, 0, "BUILD_SETTLEMENT",
                          {"vertexId": first}, "NO_PIECES")
        self.assertEqual(game.players[0].resources, before)
        game.players[0].settlements_left = SETTLEMENTS_PER_PLAYER

        ok, result = game.handle(0, "BUILD_SETTLEMENT", {"vertexId": first})
        self.assertTrue(ok)
        self.assertEqual(board.vertices[first].building,
                         {"type": "settlement", "owner": 0})
        self.assertEqual(game.players[0].resources, [0] * RESOURCE_COUNT)
        self.assertEqual(game.bank, [BANK_START] * RESOURCE_COUNT)
        self.assertEqual(game.players[0].settlements_left,
                         SETTLEMENTS_PER_PLAYER - 1)
        self.assertEqual(game.public_vp(0), 1)
        event = next(e for e in result["events"] if e["type"] == "BUILD_SETTLEMENT")
        self.assertEqual(event["data"], {"vertex": first})
        self.assertInvariant(game)

        # the adjacent vertex is now too close even though the road reaches it
        self.give(game, 0, {WOOD: 1, BRICK: 1, WHEAT: 1, WOOL: 1})
        self.expect_error(game, 0, "BUILD_SETTLEMENT",
                          {"vertexId": second}, "VERTEX_OCCUPIED")

    def test_upgrade_city_rules_and_piece_return(self):
        game = self.clean_action(seed=23)
        board = game.board
        own_vertex = board.vertices[0]
        own_vertex.building = {"type": "settlement", "owner": 0}
        game.players[0].settlements_left = SETTLEMENTS_PER_PLAYER - 1
        other_vertex = next(
            v for v in board.vertices
            if v.id != own_vertex.id and v.id not in own_vertex.neighbors)
        other_vertex.building = {"type": "settlement", "owner": 1}
        empty_vertex = next(v for v in board.vertices if v.building is None)

        self.give(game, 0, {ORE: 2, WHEAT: 3})
        before = list(game.players[0].resources)
        self.expect_error(game, 0, "UPGRADE_CITY",
                          {"vertexId": other_vertex.id}, "NOT_YOUR_SETTLEMENT")
        self.expect_error(game, 0, "UPGRADE_CITY",
                          {"vertexId": empty_vertex.id}, "NOT_YOUR_SETTLEMENT")
        self.expect_error(game, 0, "UPGRADE_CITY",
                          {"vertexId": 999}, "INVALID_VERTEX")
        self.assertEqual(game.players[0].resources, before)

        # missing one ore: nothing is deducted
        game.players[0].resources[ORE] -= 1
        game.bank[ORE] += 1
        self.expect_error(game, 0, "UPGRADE_CITY",
                          {"vertexId": own_vertex.id}, "INSUFFICIENT_RESOURCES")
        self.assertEqual(game.players[0].resources, [0, 0, 3, 0, 1])
        self.assertEqual(own_vertex.building["type"], "settlement")
        self.assertEqual(game.players[0].settlements_left,
                         SETTLEMENTS_PER_PLAYER - 1)
        self.assertEqual(game.players[0].cities_left, CITIES_PER_PLAYER)
        self.give(game, 0, {ORE: 1})

        game.players[0].cities_left = 0
        self.expect_error(game, 0, "UPGRADE_CITY",
                          {"vertexId": own_vertex.id}, "NO_PIECES")
        self.assertEqual(game.players[0].resources, [0, 0, 3, 0, 2])
        game.players[0].cities_left = CITIES_PER_PLAYER

        ok, result = game.handle(0, "UPGRADE_CITY",
                                 {"vertexId": own_vertex.id})
        self.assertTrue(ok)
        self.assertEqual(own_vertex.building, {"type": "city", "owner": 0})
        self.assertEqual(game.players[0].resources, [0] * RESOURCE_COUNT)
        self.assertEqual(game.bank, [BANK_START] * RESOURCE_COUNT)
        self.assertEqual(game.players[0].cities_left, CITIES_PER_PLAYER - 1)
        self.assertEqual(game.players[0].settlements_left,
                         SETTLEMENTS_PER_PLAYER)      # the piece came back
        self.assertEqual(game.public_vp(0), 2)
        event = next(e for e in result["events"] if e["type"] == "UPGRADE_CITY")
        self.assertEqual(event["data"], {"vertex": own_vertex.id})
        self.assertInvariant(game)

        self.give(game, 0, {ORE: 2, WHEAT: 3})
        self.expect_error(game, 0, "UPGRADE_CITY",
                          {"vertexId": own_vertex.id}, "ALREADY_CITY")


# ====================================================================== #
# development cards
# ====================================================================== #
class DevelopmentCardTests(RuleTestBase):
    def test_deck_composition(self):
        game = self.make_game(4, seed=3)
        cards = []
        while not game.dev_deck.is_empty():
            cards.append(game.dev_deck.pop())
        self.assertEqual(len(cards), 25)
        counts = {}
        for card in cards:
            counts[card] = counts.get(card, 0) + 1
        self.assertEqual(counts, DEV_CARD_SUPPLY)

    def test_buy_card_cost_multiple_buys_and_privacy(self):
        game = self.clean_action(seed=25)
        self.set_deck(game, "knight", "monopoly", "victory_point")
        self.give(game, 0, {ORE: 2, WHEAT: 2, WOOL: 2})
        player = game.players[0]

        ok, result = game.handle(0, "BUY_CARD", {})
        self.assertTrue(ok)
        self.assertEqual(result["data"], {"card": "knight"})
        self.assertEqual([c.type for c in player.dev_cards], ["knight"])
        self.assertEqual(player.dev_cards[0].turn_bought, game.turn_no)
        self.assertEqual(player.resources, [0, 0, 1, 1, 1])
        self.assertEqual(game.bank[ORE], 4)
        self.assertEqual(game.bank[WHEAT], 4)
        self.assertEqual(game.bank[WOOL], 4)

        ok, result = game.handle(0, "BUY_CARD", {})
        self.assertTrue(ok)
        self.assertEqual(result["data"], {"card": "monopoly"})
        self.assertEqual([c.type for c in player.dev_cards],
                         ["knight", "monopoly"])
        self.assertEqual(player.resources, [0] * RESOURCE_COUNT)
        self.assertEqual(game.dev_deck.size(), 1)
        self.assertInvariant(game)

        public = [e for e in result["events"] if e["type"] == "BUY_CARD"]
        detail = [e for e in result["events"] if e["type"] == "BUY_CARD_DETAIL"]
        self.assertEqual(len(public), 1)
        self.assertTrue(public[0]["public"])
        self.assertNotIn("card", public[0]["data"])
        self.assertEqual(len(detail), 1)
        self.assertFalse(detail[0]["public"])
        self.assertEqual(detail[0]["recipients"], [0])
        self.assertEqual(detail[0]["data"], {"card": "monopoly"})

        self.expect_error(game, 0, "BUY_CARD", {}, "INSUFFICIENT_RESOURCES")
        self.assertEqual(len(player.dev_cards), 2)
        self.assertEqual(game.dev_deck.size(), 1)

    def test_buy_card_rejects_empty_deck_without_payment(self):
        game = self.clean_action(seed=27)
        while not game.dev_deck.is_empty():
            game.dev_deck.pop()
        self.give(game, 0, {ORE: 1, WHEAT: 1, WOOL: 1})
        self.expect_error(game, 0, "BUY_CARD", {}, "DECK_EMPTY")
        self.assertEqual(game.players[0].resources, [0, 0, 1, 1, 1])
        self.assertEqual(game.bank, [5, 5, 4, 4, 4])
        self.assertEqual(game.players[0].dev_cards, [])
        self.assertInvariant(game)

    def test_cards_bought_this_turn_cannot_be_played(self):
        game = self.clean_action(seed=29)
        self.set_deck(game, "knight")
        self.give(game, 0, {ORE: 1, WHEAT: 1, WOOL: 1})
        game.handle(0, "BUY_CARD", {})
        self.expect_error(game, 0, "PLAY_CARD",
                          {"cardType": "knight"}, "CARD_NOT_AVAILABLE")
        self.assertEqual(game.players[0].dev_cards[0].type, "knight")

        # after a full round the same card is playable
        for _ in range(4):
            game.phase = ACTION
            game.end_turn(game.current_player())
        self.assertEqual(game.current_player(), 0)
        game.phase = ACTION
        ok, result = game.handle(0, "PLAY_CARD", {"cardType": "knight"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(game.pending_card, "knight")
        self.assertEqual(game.players[0].knights_played, 1)
        self.assertEqual(game.players[0].dev_cards, [])

    def test_one_non_victory_card_per_turn(self):
        game = self.clean_action(seed=31)
        player = game.players[0]
        player.dev_cards.extend([
            DevCard("knight", 0),
            DevCard("monopoly", 0),
            DevCard("victory_point", 0),
        ])
        self.expect_error(game, 0, "PLAY_CARD",
                          {"cardType": "victory_point"}, "CARD_NOT_PLAYABLE")
        ok, result = game.handle(0, "PLAY_CARD", {"cardType": "knight"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertGameError("WRONG_PHASE", game.end_turn, 0)
        self.expect_error(game, 0, "END_CARD_EFFECT", {}, "WRONG_PHASE")
        game.rng = FixedRng(forbid_choice=True)
        tile_id = next(t.id for t in game.board.tiles
                       if t.id != game.board.robber_tile)
        ok, result = game.handle(0, "MOVE_ROBBER", {"tileId": tile_id})
        self.assertTrue(ok)
        self.assertEqual(game.phase, ACTION)
        self.assertIsNone(game.pending_card)
        self.assertEqual(player.knights_played, 1)

        self.expect_error(game, 0, "PLAY_CARD",
                          {"cardType": "monopoly"}, "CARD_LIMIT")
        self.assertEqual(len(player.dev_cards), 2)  # victory point + monopoly
        self.assertEqual(player.cards_played_this_turn, 1)

    def test_knight_effect_moves_robber_without_discard(self):
        game = self.clean_action(seed=33)
        player = game.players[0]
        player.dev_cards.append(DevCard("knight", 0))
        # eight resource cards would normally force a discard on a 7
        self.give(game, 0, {WOOD: 3, BRICK: 3, WHEAT: 2})
        self.assertEqual(player.resource_total(), 8)

        ok, result = game.handle(0, "PLAY_CARD", {"cardType": "knight"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(game.pending_card, "knight")
        self.assertEqual(player.knights_played, 1)
        self.assertEqual(player.dev_cards, [])
        self.assertEqual(player.cards_played_this_turn, 1)

        old_robber = game.board.robber_tile
        tile_id = next(t.id for t in game.board.tiles if t.id != old_robber)
        game.rng = FixedRng(forbid_choice=True)
        ok, result = game.handle(0, "MOVE_ROBBER", {"tileId": tile_id})
        self.assertTrue(ok)
        self.assertEqual(game.phase, ACTION)
        self.assertIsNone(game.pending_card)
        self.assertFalse(game.pending_deferred)
        self.assertEqual(game.board.robber_tile, tile_id)
        self.assertEqual(game.discard_pending, {})
        self.assertInvariant(game)

    def test_road_building_card_free_roads_and_early_stop(self):
        game = self.clean_action(seed=35)
        board = game.board
        player = game.players[0]
        player.dev_cards.append(DevCard("road_building", 0))
        root = board.vertices[0]
        root.building = {"type": "settlement", "owner": 0}
        first_edge = board.edges[root.edges[0]]
        middle = first_edge.b if first_edge.a == root.id else first_edge.a
        second_edge = next(
            board.edges[eid] for eid in board.vertices[middle].edges
            if eid != first_edge.id)
        far = second_edge.b if second_edge.a == middle else second_edge.a
        third_edge = next(
            board.edges[eid] for eid in board.vertices[far].edges
            if eid != second_edge.id)

        ok, result = game.handle(0, "PLAY_CARD", {"cardType": "road_building"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(game.pending_card, "road_building")
        self.assertEqual(game.free_roads_left, 2)
        self.assertEqual(player.cards_played_this_turn, 1)

        bank_before = list(game.bank)
        self.expect_error(game, 0, "BUILD_ROAD",
                          {"edgeId": third_edge.id}, "NOT_CONNECTED")
        self.assertEqual(game.free_roads_left, 2)

        ok, result = game.handle(0, "BUILD_ROAD", {"edgeId": first_edge.id})
        self.assertTrue(ok)
        self.assertEqual(board.edges[first_edge.id].owner, 0)
        self.assertEqual(player.roads_left, ROADS_PER_PLAYER - 1)
        self.assertEqual(game.free_roads_left, 1)
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(game.bank, bank_before)
        self.assertEqual(player.resources, [0] * RESOURCE_COUNT)

        ok, result = game.handle(0, "BUILD_ROAD", {"edgeId": second_edge.id})
        self.assertTrue(ok)
        self.assertEqual(board.edges[second_edge.id].owner, 0)
        self.assertEqual(player.roads_left, ROADS_PER_PLAYER - 2)
        self.assertEqual(game.free_roads_left, 0)
        self.assertIsNone(game.pending_card)
        self.assertEqual(game.phase, ACTION)
        self.assertEqual(game.bank, bank_before)
        self.assertIn("CARD_RESOLVED", [e["type"] for e in result["events"]])

        # the effect is over: the next road must be paid for
        self.expect_error(game, 0, "BUILD_ROAD",
                          {"edgeId": third_edge.id}, "INSUFFICIENT_RESOURCES")
        self.assertIsNone(board.edges[third_edge.id].owner)
        cost = third_edge.weight
        self.give(game, 0, {WOOD: cost, BRICK: cost})
        ok, result = game.handle(0, "BUILD_ROAD", {"edgeId": third_edge.id})
        self.assertTrue(ok)
        self.assertEqual(game.players[0].resources, [0] * RESOURCE_COUNT)

        # early stop after zero or one road is allowed
        for roads_before_stop in (0, 1):
            with self.subTest(roads_before_stop=roads_before_stop):
                game = self.clean_action(seed=37)
                board = game.board
                player = game.players[0]
                player.dev_cards.append(DevCard("road_building", 0))
                root = board.vertices[0]
                root.building = {"type": "settlement", "owner": 0}
                edge = board.edges[root.edges[0]]
                ok, result = game.handle(0, "PLAY_CARD",
                                         {"cardType": "road_building"})
                self.assertTrue(ok)
                if roads_before_stop:
                    ok, result = game.handle(0, "BUILD_ROAD",
                                             {"edgeId": edge.id})
                    self.assertTrue(ok)
                    self.assertEqual(game.free_roads_left, 1)
                ok, result = game.handle(0, "END_CARD_EFFECT", {})
                self.assertTrue(ok)
                self.assertEqual(game.phase, ACTION)
                self.assertIsNone(game.pending_card)
                self.assertEqual(game.free_roads_left, 0)
                self.assertIn("CARD_RESOLVED",
                              [e["type"] for e in result["events"]])

    def test_year_of_plenty_valid_and_invalid_selection(self):
        game = self.clean_action(seed=39)
        player = game.players[0]
        player.dev_cards.append(DevCard("year_of_plenty", 0))
        ok, result = game.handle(0, "PLAY_CARD",
                                 {"cardType": "year_of_plenty"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(game.pending_card, "year_of_plenty")
        self.assertEqual(player.dev_cards, [])

        self.expect_error(game, 0, "CHOOSE_RESOURCES",
                          {"resources": [1, 1, 1, 0, 0]}, "INVALID_SELECTION")
        self.expect_error(game, 0, "CHOOSE_RESOURCES",
                          {"resources": [0, 0, 0, 0, 0]}, "INVALID_SELECTION")
        self.expect_error(game, 0, "CHOOSE_RESOURCES",
                          {"resources": [-1, 3, 0, 0, 0]}, "INVALID_PAYLOAD")
        self.expect_error(game, 1, "CHOOSE_RESOURCES",
                          {"resources": [1, 1, 0, 0, 0]}, "NOT_YOUR_TURN")
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(game.pending_card, "year_of_plenty")

        target = [BANK_START] * RESOURCE_COUNT
        target[ORE] = 1
        self.set_bank(game, target, 1)
        self.expect_error(game, 0, "CHOOSE_RESOURCES",
                          {"resources": [0, 0, 0, 0, 2]}, "BANK_EMPTY")
        self.assertEqual(game.phase, CARD_PENDING)

        before = list(player.resources)
        ok, result = game.handle(0, "CHOOSE_RESOURCES",
                                 {"resources": [1, 0, 0, 0, 1]})
        self.assertTrue(ok)
        self.assertEqual(player.resources,
                         [before[WOOD] + 1, 0, 0, 0, before[ORE] + 1])
        self.assertEqual(game.bank[WOOD], BANK_START - 1)
        self.assertEqual(game.bank[ORE], 0)
        self.assertEqual(game.phase, ACTION)
        self.assertIsNone(game.pending_card)
        self.assertInvariant(game)

    def test_year_of_plenty_deferral_when_bank_almost_empty(self):
        game = self.clean_action(seed=41)
        player = game.players[0]
        player.dev_cards.append(DevCard("year_of_plenty", 0))
        target = [1, 0, 0, 0, 0]
        self.set_bank(game, target, 1)      # total bank cards: 1

        ok, result = game.handle(0, "PLAY_CARD",
                                 {"cardType": "year_of_plenty"})
        self.assertTrue(ok)
        self.assertTrue(player.deferred_yop)
        self.assertEqual(player.dev_cards, [])
        self.assertIsNone(game.pending_card)
        self.assertEqual(game.phase, ACTION)
        event = next(e for e in result["events"] if e["type"] == "PLAY_CARD")
        self.assertTrue(event["data"]["deferred"])
        self.assertEqual(sum(game.bank), 1)

        # still only one card in the bank at the next turn: stays deferred
        game.phase = ACTION
        game.end_turn(0)
        game.phase = ACTION
        game.end_turn(1)
        game.phase = ACTION
        game.end_turn(2)
        game.phase = ACTION
        game.end_turn(3)
        self.assertEqual(game.current_player(), 0)
        self.assertEqual(game.phase, WAIT_ROLL)
        self.assertTrue(player.deferred_yop)
        self.assertIsNone(game.pending_card)

        # one more round; the bank now has enough cards to resolve the effect
        game.phase = ACTION
        game.end_turn(0)
        self.set_bank(game, [2, 1, 0, 0, 0], 1)
        game.phase = ACTION
        game.end_turn(1)
        game.phase = ACTION
        game.end_turn(2)
        game.phase = ACTION
        game.end_turn(3)
        self.assertEqual(game.current_player(), 0)
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(game.pending_card, "year_of_plenty")
        self.assertTrue(game.pending_deferred)

        self.expect_error(game, 0, "CHOOSE_RESOURCES",
                          {"resources": [1, 0, 0, 0, 0]}, "INVALID_SELECTION")
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(game.pending_card, "year_of_plenty")
        self.assertTrue(player.deferred_yop)

        ok, result = game.handle(0, "CHOOSE_RESOURCES",
                                 {"resources": [1, 1, 0, 0, 0]})
        self.assertTrue(ok)
        self.assertEqual(game.phase, WAIT_ROLL)   # deferred: roll still ahead
        self.assertIsNone(game.pending_card)
        self.assertFalse(game.pending_deferred)
        self.assertFalse(player.deferred_yop)
        self.assertEqual(player.resources[WOOD], 1)
        self.assertEqual(player.resources[BRICK], 1)
        self.assertEqual(game.bank[WOOD], 1)
        self.assertEqual(game.bank[BRICK], 0)
        self.assertInvariant(game)

        game.rng = FixedRng([1, 2])
        ok, result = game.handle(0, "ROLL_DICE", {})
        self.assertTrue(ok)
        self.assertEqual(game.phase, ACTION)

    def test_monopoly_transfers_everything(self):
        game = self.clean_action(seed=43)
        player = game.players[0]
        player.dev_cards.append(DevCard("monopoly", 0))
        self.give(game, 1, {WOOD: 2, ORE: 1})
        self.give(game, 2, {WOOD: 1})
        self.give(game, 3, {WOOD: 1, WOOL: 1})
        self.give(game, 0, {WOOD: 1})
        ok, result = game.handle(0, "PLAY_CARD", {"cardType": "monopoly"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(game.pending_card, "monopoly")

        self.expect_error(game, 0, "CHOOSE_RESOURCE",
                          {"resource": 5}, "INVALID_SELECTION")
        self.expect_error(game, 0, "CHOOSE_RESOURCE",
                          {"resource": "wood"}, "INVALID_SELECTION")
        self.expect_error(game, 1, "CHOOSE_RESOURCE",
                          {"resource": WOOD}, "NOT_YOUR_TURN")
        self.assertEqual(game.phase, CARD_PENDING)

        ok, result = game.handle(0, "CHOOSE_RESOURCE", {"resource": WOOD})
        self.assertTrue(ok)
        self.assertEqual(player.resources[WOOD], 5)
        self.assertEqual(game.players[1].resources[WOOD], 0)
        self.assertEqual(game.players[2].resources[WOOD], 0)
        self.assertEqual(game.players[3].resources[WOOD], 0)
        self.assertEqual(game.players[1].resources[ORE], 1)
        self.assertEqual(game.players[3].resources[WOOL], 1)
        self.assertEqual(game.phase, ACTION)
        self.assertIsNone(game.pending_card)
        self.assertInvariant(game)


# ====================================================================== #
# victory points and hidden information
# ====================================================================== #
class VictoryAndHiddenInfoTests(RuleTestBase):
    def test_buying_victory_point_card_wins_immediately_and_stays_hidden(self):
        game = self.clean_action(seed=45)
        player = game.players[0]
        self.place_vp_buildings(game, 0, settlements=3, cities=2)
        player.dev_cards.extend([DevCard("victory_point", 0),
                                 DevCard("victory_point", 0)])
        self.assertEqual(game.public_vp(0), 7)
        self.assertEqual(game.total_vp(0), 9)
        self.assertEqual(game.phase, ACTION)
        self.set_deck(game, "victory_point")
        self.give(game, 0, {ORE: 1, WHEAT: 1, WOOL: 1})

        ok, result = game.handle(0, "BUY_CARD", {})
        self.assertTrue(ok)
        self.assertEqual(result["data"], {"card": "victory_point"})
        self.assertEqual(game.phase, FINISHED)
        self.assertEqual(game.winner, 0)
        self.assertEqual(game.total_vp(0), WIN_POINTS)
        self.assertIsNotNone(game.match_result)
        self.assertEqual(game.match_result.winner, 0)
        self.assertEqual(game.match_result.final_points[0], 10)
        self.assertEqual(game.match_result.names[0], "P1")
        self.assertEqual(sorted(game.match_result.participants), [0, 1, 2, 3])
        self.assertIn("VICTORY", [e["type"] for e in result["events"]])
        self.assertInvariant(game)

        own = game.state_for(0)
        other = game.state_for(1)
        self.assertEqual(own["phase"], FINISHED)
        self.assertEqual(own["winner"], 0)
        self.assertEqual(own["you"]["vpTotal"], 10)
        self.assertEqual(len(own["you"]["devCards"]), 3)
        self.assertTrue(all(card["type"] == "victory_point"
                            for card in own["you"]["devCards"]))
        self.assertEqual(own["players"][0]["publicVp"], 7)
        self.assertEqual(other["players"][0]["publicVp"], 7)
        self.assertNotIn("vpTotal", other["players"][0])
        self.assertEqual(other["you"]["id"], 1)
        self.assertNotIn("victory_point", json.dumps(other, ensure_ascii=False))
        self.assertIn("victory_point", json.dumps(own, ensure_ascii=False))

        # the game is over: mutating operations are rejected
        self.expect_error(game, 0, "BUILD_ROAD", {"edgeId": 0}, "WRONG_PHASE")
        self.expect_error(game, 0, "END_TURN", {}, "WRONG_PHASE")

    def test_build_settlement_can_reach_ten_points(self):
        game = self.clean_action(seed=47)
        player = game.players[0]
        board = game.board
        target = 0
        road = board.edges[board.vertices[target].edges[0]]
        board.edges[road.id].owner = 0
        avoid = {target} | set(board.vertices[target].neighbors)
        self.place_vp_buildings(game, 0, settlements=4, cities=2, avoid=avoid)
        player.dev_cards.append(DevCard("victory_point", 0))
        self.assertEqual(game.public_vp(0), 8)
        self.assertEqual(game.total_vp(0), 9)
        self.assertEqual(player.settlements_left, 1)
        self.give(game, 0, {WOOD: 1, BRICK: 1, WHEAT: 1, WOOL: 1})

        ok, result = game.handle(0, "BUILD_SETTLEMENT", {"vertexId": target})
        self.assertTrue(ok)
        self.assertEqual(game.phase, FINISHED)
        self.assertEqual(game.winner, 0)
        self.assertEqual(game.total_vp(0), 10)
        self.assertEqual(player.settlements_left, 0)
        self.assertEqual(board.vertices[target].building,
                         {"type": "settlement", "owner": 0})
        self.assertIsNotNone(game.match_result)
        self.assertEqual(game.match_result.final_points[0], 10)
        self.assertIn("VICTORY", [e["type"] for e in result["events"]])

    def test_upgrade_to_city_can_reach_ten_points(self):
        game = self.clean_action(seed=49)
        player = game.players[0]
        board = game.board
        target = 0
        board.vertices[target].building = {"type": "settlement", "owner": 0}
        player.settlements_left -= 1
        avoid = {target} | set(board.vertices[target].neighbors)
        self.place_vp_buildings(game, 0, settlements=3, cities=2, avoid=avoid)
        player.dev_cards.append(DevCard("victory_point", 0))
        self.assertEqual(game.public_vp(0), 8)
        self.assertEqual(game.total_vp(0), 9)
        self.assertEqual(player.settlements_left, 1)
        self.give(game, 0, {ORE: 2, WHEAT: 3})

        ok, result = game.handle(0, "UPGRADE_CITY", {"vertexId": target})
        self.assertTrue(ok)
        self.assertEqual(game.phase, FINISHED)
        self.assertEqual(game.winner, 0)
        self.assertEqual(game.total_vp(0), 10)
        self.assertEqual(board.vertices[target].building,
                         {"type": "city", "owner": 0})
        self.assertEqual(player.settlements_left, 2)  # piece returned
        self.assertEqual(game.match_result.final_points[0], 10)

    def test_third_knight_award_can_win_the_game(self):
        game = self.clean_action(seed=51)
        player = game.players[0]
        self.place_vp_buildings(game, 0, settlements=4, cities=2)
        player.dev_cards.extend([DevCard("victory_point", 0),
                                 DevCard("knight", 0)])
        player.knights_played = 2
        self.assertEqual(game.public_vp(0), 8)
        self.assertEqual(game.total_vp(0), 9)
        target_tile = next(t for t in game.board.tiles
                           if t.id != game.board.robber_tile)

        ok, result = game.handle(0, "PLAY_CARD", {"cardType": "knight"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, CARD_PENDING)
        self.assertEqual(player.knights_played, 3)
        self.assertEqual(game.awards["largest_army"], 0)
        self.assertEqual(game.phase, CARD_PENDING)   # effect still pending
        game.rng = FixedRng(forbid_choice=True)
        ok, result = game.handle(0, "MOVE_ROBBER",
                                 {"tileId": target_tile.id})
        self.assertTrue(ok)
        self.assertEqual(game.phase, FINISHED)
        self.assertEqual(game.winner, 0)
        self.assertEqual(game.total_vp(0), 11)
        self.assertEqual(game.board.robber_tile, target_tile.id)
        self.assertIsNotNone(game.match_result)
        self.assertEqual(game.match_result.final_points[0], 11)
        self.assertIn("VICTORY", [e["type"] for e in result["events"]])

    def test_victory_is_only_checked_for_the_current_player(self):
        game = self.clean_action(seed=53)
        self.place_vp_buildings(game, 1, settlements=4, cities=2)
        other = game.players[1]
        other.dev_cards.extend([DevCard("victory_point", 0),
                                DevCard("victory_point", 0)])
        self.assertEqual(game.total_vp(1), 10)

        edge = next(
            e for e in game.board.edges
            if e.weight == 1
            and game.board.vertices[e.a].building is None
            and game.board.vertices[e.b].building is None)
        game.board.vertices[edge.a].building = {"type": "settlement", "owner": 0}
        self.give(game, 0, {WOOD: 1, BRICK: 1})
        ok, result = game.handle(0, "BUILD_ROAD", {"edgeId": edge.id})
        self.assertTrue(ok)
        self.assertEqual(game.phase, ACTION)
        self.assertIsNone(game.winner)
        self.assertIsNone(game.match_result)

        ok, result = game.handle(0, "END_TURN", {})
        self.assertTrue(ok)
        self.assertEqual(game.current_player(), 1)
        self.assertEqual(game.phase, FINISHED)
        self.assertEqual(game.winner, 1)
        self.assertIsNotNone(game.match_result)
        self.assertEqual(game.match_result.winner, 1)
        self.assertEqual(game.match_result.final_points[1], 10)
        event_types = [e["type"] for e in result["events"]]
        self.assertIn("TURN_START", event_types)
        self.assertIn("VICTORY", event_types)


# ====================================================================== #
# awards and route advisor
# ====================================================================== #
class AwardAndRouteTests(RuleTestBase):
    def test_longest_road_award_threshold_ties_and_retention(self):
        game = self.clean_action(seed=55)
        board = game.board
        path_0 = self.simple_path(game, 9)
        self.assertIsNotNone(path_0)
        path_1 = self.simple_path(game, 9, blocked_vertices=set(
            self.path_vertices(game, path_0)))
        self.assertIsNotNone(path_1)
        path_2 = self.simple_path(game, 9, blocked_vertices=set(
            self.path_vertices(game, path_0))
            | set(self.path_vertices(game, path_1)))
        self.assertIsNotNone(path_2)

        def refresh():
            game.recompute_awards()
            return game.awards["longest_road"]

        # fewer than five edges is not enough
        self.set_edges(game, path_0[:4], 0)
        self.assertEqual(refresh(), None)
        self.assertEqual(game.longest_road_for(0)[0], 4)
        self.assertEqual(game.public_vp(0), 0)

        self.set_edges(game, path_0[4:5], 0)
        self.assertEqual(refresh(), 0)
        self.assertEqual(game.public_vp(0), 2)

        # a tie at the top with no previous holder keeps the award empty
        self.set_edges(game, path_1[:5], 1)
        self.assertEqual(refresh(), 0)  # previous holder 0 is still on top
        self.set_edges(game, path_0[5:6], 0)
        self.assertEqual(refresh(), 0)
        self.set_edges(game, path_1[5:6], 1)
        self.assertEqual(refresh(), 0)  # tie at 6, previous holder 0
        self.set_edges(game, path_1[6:7], 1)
        self.assertEqual(refresh(), 1)  # unique leader changes
        self.set_edges(game, path_0[6:7], 0)
        self.assertEqual(refresh(), 1)  # tie at 7, previous holder 1 keeps it

        self.set_edges(game, path_2[:7], 2)
        self.assertEqual(refresh(), 1)  # tie at 7, previous holder 1
        self.set_edges(game, path_2[7:8], 2)
        self.assertEqual(refresh(), 2)  # unique leader changes
        self.set_edges(game, path_0[7:8], 0)
        self.assertEqual(refresh(), 2)  # tie at 8, previous holder 2
        self.set_edges(game, path_1[7:8], 1)
        self.assertEqual(refresh(), 2)  # three-way tie, previous holder 2

        self.set_edges(game, path_0[8:9], 0)
        self.assertEqual(refresh(), 0)  # unique 9
        self.set_edges(game, path_1[8:9], 1)
        self.assertEqual(refresh(), 0)  # tie at 9, previous holder 0
        self.set_edges(game, path_2[8:9], 2)
        self.assertEqual(refresh(), 0)  # three-way tie, previous holder 0

        # previous holder is no longer on top and the leaders tie -> nobody
        self.set_edges(game, path_0[7:9], None)
        self.assertEqual(refresh(), None)
        self.assertEqual(game.longest_road_for(0)[0], 7)
        self.assertEqual(game.public_vp(0), 0)
        self.assertEqual(game.public_vp(1), 0)

        ok, result = game.handle(0, "LONGEST_ROAD", {"playerId": 1})
        self.assertTrue(ok)
        self.assertEqual(result["data"]["length"], 9)
        self.assertIsNone(result["data"]["holder"])
        self.assertEqual(len(result["data"]["edges"]), 9)
        self.expect_error(game, 0, "LONGEST_ROAD",
                          {"playerId": 99}, "UNKNOWN_PLAYER")

    def test_longest_road_ends_on_but_cannot_cross_opponent_building(self):
        game = self.clean_action(seed=57)
        board = game.board
        path = self.simple_path(game, 6)
        self.assertIsNotNone(path)
        vertices = self.path_vertices(game, path)
        self.set_edges(game, path, 0)

        board.vertices[vertices[-1]].building = {"type": "settlement", "owner": 1}
        game.recompute_awards()
        self.assertEqual(game.longest_road_for(0)[0], 6)
        self.assertEqual(game.awards["longest_road"], 0)

        board.vertices[vertices[-1]].building = None
        board.vertices[vertices[3]].building = {"type": "settlement", "owner": 1}
        game.recompute_awards()
        self.assertEqual(game.longest_road_for(0)[0], 3)
        self.assertIsNone(game.awards["longest_road"])

    def test_largest_army_award_threshold_and_ties(self):
        game = self.clean_action(seed=59)
        self.reset_board(game)

        def refresh():
            game.recompute_awards()
            return game.awards["largest_army"]

        game.players[0].knights_played = 2
        self.assertEqual(refresh(), None)
        game.players[0].knights_played = 3
        self.assertEqual(refresh(), 0)
        self.assertEqual(game.public_vp(0), 2)

        game.players[1].knights_played = 3
        self.assertEqual(refresh(), 0)          # previous holder keeps the tie
        game.players[2].knights_played = 4
        self.assertEqual(refresh(), 2)          # unique leader changes
        game.players[0].knights_played = 4
        self.assertEqual(refresh(), 2)          # tie, previous holder 2
        game.players[1].knights_played = 4
        self.assertEqual(refresh(), 2)          # three-way tie, holder 2
        game.players[2].knights_played = 2
        self.assertEqual(refresh(), None)       # holder dropped off the top
        game.players[0].knights_played = 5
        self.assertEqual(refresh(), 0)
        game.players[1].knights_played = 5
        self.assertEqual(refresh(), 0)          # tie, previous holder 0

    def test_route_advisor_bfs_vs_dijkstra_and_blocking(self):
        game = self.clean_action(seed=61)
        board = game.board
        src = 0
        found = None
        for target in range(1, len(board.vertices)):
            def neighbors(u):
                result = []
                for eid in board.vertices[u].edges:
                    edge = board.edges[eid]
                    result.append(edge.b if edge.a == u else edge.a)
                return result

            distance, parent = bfs(len(board.vertices), [src], neighbors)
            if distance[target] != 2:
                continue
            shortest = reconstruct_path(parent, target)
            shortest_edges = [board.vertex_between(a, b)
                              for a, b in zip(shortest, shortest[1:])]
            alternative = None
            for extra_length in (3, 4, 5):
                alternative = self.simple_path_between(
                    game, src, target, extra_length,
                    avoid_edges=set(shortest_edges))
                if alternative is not None:
                    break
            if alternative is not None:
                found = (target, shortest, shortest_edges, alternative)
                break
        self.assertIsNotNone(found)
        target, shortest, shortest_edges, alternative = found
        alternative_length = len(alternative)

        for edge in board.edges:
            edge.weight = 3
        for eid in alternative:
            board.edges[eid].weight = 1
        board.vertices[src].building = {"type": "settlement", "owner": 0}

        data = game.suggest_route(0, target)
        self.assertEqual(data["target"], target)
        self.assertEqual(data["sources"], [src])
        bfs_result = data["bfs"]
        dijkstra_result = data["dijkstra"]
        self.assertTrue(bfs_result["reachable"])
        self.assertTrue(dijkstra_result["reachable"])
        self.assertEqual(bfs_result["algorithm"], "bfs")
        self.assertEqual(dijkstra_result["algorithm"], "dijkstra")
        self.assertEqual(bfs_result["newRoads"], 2)
        self.assertEqual(bfs_result["totalWeight"], 6)
        self.assertEqual(bfs_result["wood"], 6)
        self.assertEqual(bfs_result["brick"], 6)
        self.assertEqual(bfs_result["vertices"], shortest)
        self.assertEqual(bfs_result["edges"], shortest_edges)
        self.assertEqual(dijkstra_result["newRoads"], alternative_length)
        self.assertEqual(dijkstra_result["totalWeight"], alternative_length)
        self.assertEqual(dijkstra_result["wood"], alternative_length)
        self.assertEqual(dijkstra_result["brick"], alternative_length)
        self.assertEqual(dijkstra_result["edges"], alternative)
        self.assertEqual(dijkstra_result["vertices"][0], src)
        self.assertEqual(dijkstra_result["vertices"][-1], target)

        # target already a source -> zero new roads
        game2 = self.clean_action(seed=63)
        game2.board.vertices[5].building = {"type": "settlement", "owner": 0}
        data = game2.suggest_route(0, 5)
        for key in ("bfs", "dijkstra"):
            result = data[key]
            self.assertTrue(result["reachable"])
            self.assertEqual(result["newRoads"], 0)
            self.assertEqual(result["edges"], [])
            self.assertEqual(result["vertices"], [5])
            self.assertEqual(result["totalWeight"], 0)

        # an opponent building can never be a route target
        game2.board.vertices[7].building = {"type": "settlement", "owner": 1}
        data = game2.suggest_route(0, 7)
        self.assertFalse(data["bfs"]["reachable"])
        self.assertFalse(data["dijkstra"]["reachable"])
        self.assertIsNone(data["bfs"]["newRoads"])
        self.assertEqual(data["bfs"]["vertices"], [])
        self.assertGameError("INVALID_VERTEX", game2.suggest_route, 0, 999)


# ====================================================================== #
# trading
# ====================================================================== #
class TradeTests(RuleTestBase):
    def test_player_trade_propose_accept_reject_cancel(self):
        game = self.clean_action(seed=65)
        self.give(game, 0, {WOOD: 2, BRICK: 1})
        self.give(game, 1, {WHEAT: 1})
        bank_before = list(game.bank)

        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 0,
                           "give": [1, 0, 0, 0, 0],
                           "want": [1, 0, 0, 0, 0]}, "INVALID_RECEIVER")
        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 99,
                           "give": [1, 0, 0, 0, 0],
                           "want": [1, 0, 0, 0, 0]}, "INVALID_RECEIVER")
        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 1,
                           "give": [0, 0, 0, 0, 0],
                           "want": [1, 0, 0, 0, 0]}, "INVALID_TRADE")
        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 1,
                           "give": [1, 0, 0, 0, 0],
                           "want": [0, 0, 0, 0, 0]}, "INVALID_TRADE")
        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 1,
                           "give": [-1, 2, 0, 0, 0],
                           "want": [1, 0, 0, 0, 0]}, "INVALID_PAYLOAD")
        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 1, "give": [1, 2, 3],
                           "want": [1, 0, 0, 0, 0]}, "INVALID_PAYLOAD")
        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 1,
                           "give": [3, 0, 0, 0, 0],
                           "want": [1, 0, 0, 0, 0]}, "INSUFFICIENT_RESOURCES")
        self.expect_error(game, 1, "PROPOSE_TRADE",
                          {"receiverId": 2,
                           "give": [0, 0, 1, 0, 0],
                           "want": [1, 0, 0, 0, 0]}, "NOT_YOUR_TURN")
        game.phase = WAIT_ROLL
        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 1,
                           "give": [1, 0, 0, 0, 0],
                           "want": [1, 0, 0, 0, 0]}, "WRONG_PHASE")
        game.phase = ACTION
        self.assertIsNone(game.pending_trade)

        ok, result = game.handle(0, "PROPOSE_TRADE",
                                 {"receiverId": 1,
                                  "give": [2, 0, 0, 0, 0],
                                  "want": [0, 0, 1, 0, 1]})
        self.assertTrue(ok)
        self.assertEqual(result["data"], {"tradeId": "t1"})
        self.assertEqual(game.phase, TRADE_PENDING)
        self.assertEqual(game.pending_trade.id, "t1")
        self.assertEqual(game.pending_trade.proposer, 0)
        self.assertEqual(game.pending_trade.receiver, 1)
        self.assertEqual(game.pending_trade.give, [2, 0, 0, 0, 0])
        self.assertEqual(game.pending_trade.want, [0, 0, 1, 0, 1])
        self.assertEqual(game.players[0].resources, [2, 1, 0, 0, 0])
        self.assertEqual(game.players[1].resources, [0, 0, 1, 0, 0])
        self.assertEqual(game.bank, bank_before)

        # only accept / reject / cancel are possible while a trade is open
        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 1,
                           "give": [1, 0, 0, 0, 0],
                           "want": [1, 0, 0, 0, 0]}, "WRONG_PHASE")
        self.expect_error(game, 0, "BUILD_ROAD",
                          {"edgeId": 0}, "WRONG_PHASE")
        self.expect_error(game, 0, "ROLL_DICE", {}, "WRONG_PHASE")
        self.expect_error(game, 1, "ACCEPT_TRADE",
                          {"tradeId": "t999"}, "TRADE_NOT_FOUND")
        self.expect_error(game, 1, "REJECT_TRADE",
                          {"tradeId": "t999"}, "TRADE_NOT_FOUND")
        self.expect_error(game, 0, "CANCEL_TRADE",
                          {"tradeId": "t999"}, "TRADE_NOT_FOUND")
        self.expect_error(game, 0, "ACCEPT_TRADE",
                          {"tradeId": "t1"}, "NOT_TRADE_RECEIVER")
        self.expect_error(game, 2, "ACCEPT_TRADE",
                          {"tradeId": "t1"}, "NOT_TRADE_RECEIVER")
        self.expect_error(game, 0, "REJECT_TRADE",
                          {"tradeId": "t1"}, "NOT_TRADE_RECEIVER")
        self.expect_error(game, 1, "CANCEL_TRADE",
                          {"tradeId": "t1"}, "NOT_TRADE_PROPOSER")
        self.assertEqual(game.phase, TRADE_PENDING)
        self.assertIsNotNone(game.pending_trade)

        # a pause keeps the pending trade and resumes into it
        game.pause()
        self.assertEqual(game.phase, PAUSED)
        self.expect_error(game, 1, "ACCEPT_TRADE",
                          {"tradeId": "t1"}, "WRONG_PHASE")
        game.resume()
        self.assertEqual(game.phase, TRADE_PENDING)
        self.assertEqual(game.pending_trade.id, "t1")

        # receiver cannot pay -> atomic failure, the offer stays open
        self.expect_error(game, 1, "ACCEPT_TRADE",
                          {"tradeId": "t1"}, "INSUFFICIENT_RESOURCES")
        self.assertEqual(game.phase, TRADE_PENDING)
        self.assertEqual(game.players[0].resources, [2, 1, 0, 0, 0])
        self.assertEqual(game.players[1].resources, [0, 0, 1, 0, 0])

        self.give(game, 1, {ORE: 1})
        ok, result = game.handle(1, "ACCEPT_TRADE", {"tradeId": "t1"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, ACTION)
        self.assertIsNone(game.pending_trade)
        self.assertEqual(game.players[0].resources, [0, 1, 1, 0, 1])
        self.assertEqual(game.players[1].resources, [2, 0, 0, 0, 0])
        self.assertEqual(game.trade_count, 1)
        self.assertIn("TRADE_ACCEPTED",
                      [e["type"] for e in result["events"]])
        self.assertInvariant(game)
        self.expect_error(game, 1, "ACCEPT_TRADE",
                          {"tradeId": "t1"}, "WRONG_PHASE")

        # rejection keeps every resource untouched
        ok, result = game.handle(0, "PROPOSE_TRADE",
                                 {"receiverId": 1,
                                  "give": [0, 0, 1, 0, 0],
                                  "want": [1, 0, 0, 0, 0]})
        self.assertTrue(ok)
        self.assertEqual(result["data"], {"tradeId": "t2"})
        before_0 = list(game.players[0].resources)
        before_1 = list(game.players[1].resources)
        self.expect_error(game, 2, "REJECT_TRADE",
                          {"tradeId": "t2"}, "NOT_TRADE_RECEIVER")
        ok, result = game.handle(1, "REJECT_TRADE", {"tradeId": "t2"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, ACTION)
        self.assertIsNone(game.pending_trade)
        self.assertEqual(game.players[0].resources, before_0)
        self.assertEqual(game.players[1].resources, before_1)
        self.assertEqual(game.trade_count, 1)
        self.assertIn("TRADE_REJECTED", [e["type"] for e in result["events"]])

        # cancellation keeps every resource untouched
        ok, result = game.handle(0, "PROPOSE_TRADE",
                                 {"receiverId": 1,
                                  "give": [0, 0, 1, 0, 0],
                                  "want": [1, 0, 0, 0, 0]})
        self.assertTrue(ok)
        self.assertEqual(result["data"], {"tradeId": "t3"})
        self.expect_error(game, 1, "CANCEL_TRADE",
                          {"tradeId": "t3"}, "NOT_TRADE_PROPOSER")
        ok, result = game.handle(0, "CANCEL_TRADE", {"tradeId": "t3"})
        self.assertTrue(ok)
        self.assertEqual(game.phase, ACTION)
        self.assertIsNone(game.pending_trade)
        self.assertEqual(game.players[0].resources, before_0)
        self.assertEqual(game.players[1].resources, before_1)
        self.assertEqual(game.trade_count, 1)
        self.assertIn("TRADE_CANCELLED", [e["type"] for e in result["events"]])

    def test_bank_trade_four_to_one(self):
        game = self.clean_action(seed=67)
        self.give(game, 0, {WOOD: 3})
        before = list(game.players[0].resources)
        self.expect_error(game, 0, "BANK_TRADE",
                          {"giveType": WOOD, "wantType": BRICK},
                          "INSUFFICIENT_RESOURCES")
        self.assertEqual(game.players[0].resources, before)

        self.give(game, 0, {WOOD: 1})
        self.give(game, 2, {ORE: 5})         # bank has no ore left
        self.expect_error(game, 1, "BANK_TRADE",
                          {"giveType": WOOD, "wantType": BRICK},
                          "NOT_YOUR_TURN")
        self.expect_error(game, 0, "BANK_TRADE",
                          {"giveType": WOOD, "wantType": WOOD},
                          "INVALID_TRADE")
        self.expect_error(game, 0, "BANK_TRADE",
                          {"giveType": 5, "wantType": BRICK},
                          "INVALID_SELECTION")
        self.expect_error(game, 0, "BANK_TRADE",
                          {"giveType": WOOD, "wantType": -1},
                          "INVALID_SELECTION")
        self.expect_error(game, 0, "BANK_TRADE",
                          {"giveType": WOOD, "wantType": ORE}, "BANK_EMPTY")
        self.assertEqual(game.players[0].resources, [4, 0, 0, 0, 0])

        ok, result = game.handle(0, "BANK_TRADE",
                                 {"giveType": WOOD, "wantType": BRICK})
        self.assertTrue(ok)
        self.assertEqual(game.players[0].resources, [0, 1, 0, 0, 0])
        self.assertEqual(game.bank[WOOD], BANK_START)
        self.assertEqual(game.bank[BRICK], BANK_START - 1)
        self.assertEqual(game.bank[ORE], 0)
        self.assertEqual(game.trade_count, 1)
        event = next(e for e in result["events"] if e["type"] == "BANK_TRADE")
        self.assertEqual(event["data"], {"give": WOOD, "want": BRICK})
        self.assertInvariant(game)

        self.expect_error(game, 0, "BANK_TRADE",
                          {"giveType": WOOD, "wantType": BRICK},
                          "INSUFFICIENT_RESOURCES")
        game.phase = ROBBER
        self.expect_error(game, 0, "BANK_TRADE",
                          {"giveType": BRICK, "wantType": WHEAT},
                          "WRONG_PHASE")


# ====================================================================== #
# turn flow and connection handling
# ====================================================================== #
class TurnAndConnectionTests(RuleTestBase):
    def test_end_turn_rotates_order_and_resets_turn_state(self):
        game = self.clean_action(seed=69)
        game.players[0].cards_played_this_turn = 1
        game.dice = {"d1": 1, "d2": 2, "total": 3}
        ok, result = game.handle(0, "END_TURN", {})
        self.assertTrue(ok)
        self.assertEqual(game.current_player(), 1)
        self.assertEqual(game.turn_no, 2)
        self.assertEqual(game.phase, WAIT_ROLL)
        self.assertIsNone(game.dice)
        self.assertEqual(game.players[1].cards_played_this_turn, 0)

        self.assertGameError("NOT_YOUR_TURN", game.roll_dice, 2)
        self.assertGameError("WRONG_PHASE", game.build_road, 1, 0)
        self.assertGameError("WRONG_PHASE", game.build_settlement, 1, 0)
        self.assertGameError("WRONG_PHASE", game.upgrade_city, 1, 0)
        self.assertGameError("WRONG_PHASE", game.buy_card, 1)
        self.assertGameError("WRONG_PHASE", game.play_card, 1, "knight")
        self.assertGameError("WRONG_PHASE", game.propose_trade, 1, 2,
                             [1, 0, 0, 0, 0], [1, 0, 0, 0, 0])
        self.assertGameError("WRONG_PHASE", game.bank_trade, 1, WOOD, BRICK)
        self.assertGameError("WRONG_PHASE", game.move_robber, 1, 0)
        self.assertGameError("WRONG_PHASE", game.end_turn, 1)

        for expected in (1, 2, 3):
            self.assertEqual(game.current_player(), expected)
            game.phase = ACTION
            game.end_turn(expected)
        self.assertEqual(game.current_player(), 0)
        self.assertEqual(game.turn_no, 5)

    def test_pause_resume_and_abort(self):
        lobby = Game(3, seed=70)
        lobby.pause()
        self.assertEqual(lobby.phase, LOBBY)

        game = self.make_game(3, seed=71)
        self.finish_setup(game)
        self.assertEqual(game.phase, WAIT_ROLL)
        version = game.version
        game.pause()
        self.assertEqual(game.phase, PAUSED)
        self.assertEqual(game.version, version + 1)
        self.assertEqual(game._resume_phase, WAIT_ROLL)
        self.assertIsNotNone(game.paused_at)
        self.assertEqual(game.events[game.events.size() - 1]["type"], "PAUSED")
        self.assertGameError("WRONG_PHASE", game.roll_dice, game.current_player())

        game.paused_at = 123.0
        game.pause()
        self.assertEqual(game.phase, PAUSED)
        self.assertNotEqual(game.paused_at, 123.0)
        self.assertEqual(game._resume_phase, WAIT_ROLL)

        game.resume()
        self.assertEqual(game.phase, WAIT_ROLL)
        self.assertIsNone(game.paused_at)
        self.assertEqual(game.events[game.events.size() - 1]["type"], "RESUMED")
        version = game.version
        game.resume()
        self.assertEqual(game.phase, WAIT_ROLL)
        self.assertEqual(game.version, version)

        # a pending card effect survives a pause/resume cycle
        pid = game.current_player()
        game.players[pid].dev_cards.append(DevCard("monopoly", 0))
        game.phase = ACTION
        game.play_card(pid, "monopoly")
        self.assertEqual(game.phase, CARD_PENDING)
        game.pause()
        self.assertEqual(game.phase, PAUSED)
        game.resume()
        self.assertEqual(game.phase, CARD_PENDING)
        game.choose_resource(pid, WOOD)
        self.assertEqual(game.phase, ACTION)

        game.pause()
        version = game.version
        game.abort()
        self.assertEqual(game.phase, FINISHED)
        self.assertIsNone(game.winner)
        self.assertIsNone(game.match_result)
        self.assertEqual(game.version, version + 1)
        self.assertEqual(game.events[game.events.size() - 1]["type"], "ABORTED")

        version = game.version
        game.abort()
        game.resume()
        game.pause()
        self.assertEqual(game.phase, FINISHED)
        self.assertEqual(game.version, version)


# ====================================================================== #
# dispatcher / state serialisation
# ====================================================================== #
class DispatcherTests(RuleTestBase):
    def test_get_state_and_error_rollback(self):
        game = self.clean_action(seed=73)
        version = game.version
        size = game.events.size()
        sequence = game.event_seq
        ok, result = game.handle(0, "GET_STATE", {})
        self.assertTrue(ok)
        self.assertEqual(result["data"], game.state_for(0))
        self.assertEqual(game.version, version)
        self.assertEqual(game.events.size(), size)
        self.assertEqual(game.event_seq, sequence)

        self.expect_error(game, 0, "NOPE", {}, "UNKNOWN_MESSAGE")
        self.expect_error(game, 0, "BUILD_ROAD", {}, "INVALID_PAYLOAD")
        self.expect_error(game, 0, "PLACE_INITIAL",
                          {"vertexId": "abc", "edgeId": 0}, "INVALID_PAYLOAD")
        self.expect_error(game, 0, "PROPOSE_TRADE",
                          {"receiverId": 1, "give": "bad",
                           "want": [1, 0, 0, 0, 0]}, "INVALID_PAYLOAD")
        self.expect_error(game, 0, "MOVE_ROBBER", {}, "INVALID_PAYLOAD")
        self.expect_error(game, 0, "SUGGEST_ROUTE",
                          {"vertexId": 999}, "INVALID_VERTEX")
        self.assertEqual(game.version, version)
        self.assertEqual(game.events.size(), size)
        self.assertEqual(game.event_seq, sequence)
        self.assertIsNone(game.pending_trade)

    def test_public_state_hides_private_information(self):
        game = self.clean_action(seed=75)
        game.players[0].resources[:] = [1, 2, 3, 4, 5]
        game.players[0].dev_cards.append(DevCard("victory_point", 0))
        state = game.state_for(1)
        self.assertEqual(state["players"][0]["resourceCount"], 15)
        self.assertEqual(state["players"][0]["devCount"], 1)
        self.assertNotIn("resources", state["players"][0])
        self.assertNotIn("devCards", state["players"][0])
        self.assertNotIn("victory_point", json.dumps(state, ensure_ascii=False))
        own = game.state_for(0)
        self.assertEqual(own["you"]["resources"], [1, 2, 3, 4, 5])
        self.assertEqual(own["you"]["devCards"],
                         [{"type": "victory_point", "turnBought": 0}])
        self.assertEqual(own["you"]["vpTotal"], 1)


if __name__ == "__main__":
    unittest.main()
