"""End-to-end tests: real TCP sockets against a live authoritative server.

Each test starts a real ``CatanServer`` on an ephemeral port in a background
thread and talks to it through raw newline-delimited JSON sockets (the same
framing the GUI client uses).  The server runs its own processing thread, so
these tests also exercise the threading model, the request queue, the
idempotency cache, pause/resume on disconnect, the watchdog and persistence.
"""

import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.constants import (  # noqa: E402
    ACTION,
    BANK_START,
    CITIES_PER_PLAYER,
    FINISHED,
    LOBBY,
    ORE,
    PAUSED,
    RESOURCE_COUNT,
    ROADS_PER_PLAYER,
    SETTLEMENTS_PER_PLAYER,
    SETUP_FORWARD,
    SETUP_REVERSE,
    WAIT_ROLL,
    WHEAT,
    WIN_POINTS,
    WOOL,
    WOOD,
)
from core.ds.stack import Stack  # noqa: E402
from core.models import DevCard  # noqa: E402
from server.app import CatanServer  # noqa: E402
from server.protocol import LineReader, encode  # noqa: E402
from tools.bot_client import pick_setup  # noqa: E402


class FixedRng:
    def __init__(self, dice):
        self._dice = list(dice)

    def randint(self, low, high):
        value = self._dice.pop(0)
        if not (low <= value <= high):
            raise AssertionError(f"dice value {value} outside [{low}, {high}]")
        return value


class RawClient:
    """Synchronous test client speaking the newline-delimited JSON protocol."""

    def __init__(self, host, port, label="client"):
        self.label = label
        self.sock = socket.create_connection((host, port), timeout=5)
        self.sock.settimeout(0.2)
        self.reader = LineReader()
        self.inbox = []
        self._seq = 0
        self.closed = False

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    def send_raw(self, data: bytes):
        self.sock.sendall(data)

    def send(self, mtype, payload=None, request_id=None):
        self._seq += 1
        if request_id is None:
            request_id = f"{self.label}-{self._seq}"
        message = {"type": mtype, "requestId": request_id}
        if payload is not None:
            message["payload"] = payload
        self.sock.sendall(encode(message))
        return request_id

    # ------------------------------------------------------------------ #
    def _read(self, timeout):
        self.sock.settimeout(timeout)
        try:
            chunk = self.sock.recv(65536)
        except socket.timeout:
            return False
        if not chunk:
            raise EOFError(f"{self.label}: connection closed by server")
        self.inbox.extend(self.reader.feed(chunk))
        return True

    def _take(self, predicate):
        for index, message in enumerate(self.inbox):
            if predicate(message):
                return self.inbox.pop(index)
        return None

    def expect(self, predicate, timeout=5.0, desc="message"):
        deadline = time.time() + timeout
        while True:
            found = self._take(predicate)
            if found is not None:
                return found
            remaining = deadline - time.time()
            if remaining <= 0:
                types = [m.get("type") for m in self.inbox]
                raise AssertionError(
                    f"{self.label}: timed out waiting for {desc}; inbox={types}")
            if self._read(min(0.2, remaining)):
                continue

    def expect_type(self, mtype, timeout=5.0, **conditions):
        def match(message):
            if message.get("type") != mtype:
                return False
            return all(message.get(key) == value for key, value in conditions.items())
        return self.expect(match, timeout, f"{mtype} {conditions}")

    def expect_ack(self, request_id, timeout=5.0):
        return self.expect(
            lambda m: m.get("type") == "ACK" and m.get("requestId") == request_id,
            timeout, f"ACK {request_id}")

    def expect_error(self, request_id, code=None, timeout=5.0):
        def match(message):
            if message.get("type") != "ERROR":
                return False
            if request_id is not None and message.get("requestId") != request_id:
                return False
            return code is None or message.get("code") == code
        return self.expect(match, timeout, f"ERROR {request_id} {code}")

    def expect_state(self, predicate=None, timeout=5.0):
        def match(message):
            if message.get("type") != "STATE_UPDATE":
                return False
            return predicate is None or predicate(message.get("state") or {})
        return self.expect(match, timeout, "STATE_UPDATE")["state"]

    def drain_quiet(self, seconds=0.15):
        """Read whatever is already on the wire without waiting long."""
        deadline = time.time() + seconds
        while time.time() < deadline:
            if not self._read(0.02):
                continue


class IntegrationTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="catan_it_")
        self.addCleanup(self._tmp.cleanup)
        self.servers = []

    def start_server(self, num_players=4, seed=7, subdir="data", **kwargs):
        data_dir = os.path.join(self._tmp.name, subdir)
        server = CatanServer(
            host="127.0.0.1", port=0, num_players=num_players,
            data_dir=data_dir, seed=seed, verbose=False, **kwargs)
        thread = threading.Thread(target=server.start, daemon=True)
        thread.start()
        self.assertTrue(server.ready.wait(5), "server did not start")
        server._test_thread = thread
        self.servers.append(server)
        self.addCleanup(server.stop)
        return server

    def connect(self, server, label="c"):
        client = RawClient("127.0.0.1", server.port, label)
        self.addCleanup(client.close)
        return client

    def join(self, client, name):
        request_id = client.send("JOIN", {"name": name})
        welcome = client.expect(
            lambda m: m.get("type") == "WELCOME" and m.get("requestId") == request_id,
            desc=f"WELCOME for {name}")
        return welcome

    def join_all(self, server, names):
        clients = []
        welcomes = []
        for index, name in enumerate(names):
            client = self.connect(server, f"p{index}")
            welcomes.append(self.join(client, name))
            clients.append(client)
        return clients, welcomes

    def wait_until(self, predicate, timeout=5.0, message="condition"):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        self.fail(f"timed out waiting for {message}")

    def complete_setup(self, server, clients, timeout=10.0):
        game = server.game
        deadline = time.time() + timeout
        while game.phase in (SETUP_FORWARD, SETUP_REVERSE):
            self.assertLess(time.time(), deadline, "setup did not finish in time")
            pid = game.current_player()
            state = game.state_for(pid)
            choice = pick_setup(state)
            self.assertIsNotNone(choice)
            rid = clients[pid].send("PLACE_INITIAL",
                                    {"vertexId": choice[0], "edgeId": choice[1]})
            ack = clients[pid].expect_ack(rid)
            self.assertIsNone(ack["data"])
        self.assertEqual(game.phase, WAIT_ROLL)
        self.assertEqual(game.turn_no, 1)

    # ------------------------------------------------------------------ #
    def patch_near_win_for_player0(self, server, seed=1):
        """White-box arrangement: player 0 has 9 VP and can buy a VP card."""
        game = server.game
        board = game.board
        for vertex in board.vertices:
            vertex.building = None
        for edge in board.edges:
            edge.owner = None
        for player in game.players:
            player.resources[:] = [0] * RESOURCE_COUNT
            player.dev_cards.clear()
            player.roads_left = ROADS_PER_PLAYER
            player.settlements_left = SETTLEMENTS_PER_PLAYER
            player.cities_left = CITIES_PER_PLAYER
            player.knights_played = 0
            player.cards_played_this_turn = 0
            player.deferred_yop = False
        game.bank[:] = [BANK_START] * RESOURCE_COUNT
        board.robber_tile = next(t.id for t in board.tiles if t.type == "desert")
        game.turn_order = [0, 1, 2, 3]
        game.current_index = 0
        game.turn_no = 5
        game.phase = ACTION
        game.pending_card = None
        game.pending_deferred = False
        game.free_roads_left = 0
        game.pending_trade = None
        game.discard_pending = {}
        game.dice = None
        game.awards = {"longest_road": None, "largest_army": None}
        game.road_lengths = {player.id: 0 for player in game.players}
        game.trade_count = 2

        player = game.players[0]
        # 2 cities (4 VP) + 3 settlements (3 VP) = 7 public VP
        for vid, kind in ((0, "city"), (1, "city"), (2, "settlement"),
                          (3, "settlement"), (4, "settlement")):
            board.vertices[vid].building = {"type": kind, "owner": 0}
        player.cities_left -= 2
        player.settlements_left -= 3
        # 2 hidden victory point cards -> 9 total VP before the purchase
        player.dev_cards.extend([DevCard("victory_point", 0),
                                 DevCard("victory_point", 0)])
        for resource in (ORE, WHEAT, WOOL):
            game.bank[resource] -= 1
            player.resources[resource] += 1
        deck = Stack(4)
        deck.push("victory_point")
        game.dev_deck = deck
        self.assertEqual(game.public_vp(0), 7)
        self.assertEqual(game.total_vp(0), 9)


# ====================================================================== #
# joining, framing, validation
# ====================================================================== #
class JoinAndProtocolTests(IntegrationTestBase):
    def test_join_protocol_errors_and_lobby_to_setup(self):
        server = self.start_server(num_players=4, seed=5)
        game = server.game

        c0 = self.connect(server, "c0")
        # malformed JSON frame -> BAD_JSON error without requestId
        c0.send_raw(b"{this is not json}\n")
        bad = c0.expect(lambda m: m.get("type") == "ERROR" and m.get("code") == "BAD_JSON")
        self.assertIsNone(bad.get("requestId"))

        # any game message before JOIN is rejected
        rid = c0.send("GET_STATE")
        err = c0.expect_error(rid, "NOT_JOINED")
        self.assertIsNone(err.get("version"))

        # join as the first player
        welcome = self.join(c0, "Ali")
        self.assertEqual(welcome["playerId"], 0)
        self.assertEqual(welcome["numPlayers"], 4)
        self.assertEqual(welcome["gameId"], game.game_id)
        self.assertTrue(welcome["token"])
        self.assertEqual(welcome["profile"], {
            "id": 1, "name": "Ali", "matches": 0, "wins": 0, "totalPoints": 0,
        })
        self.assertEqual(server.profiles_by_pid[0].name, "Ali")
        self.assertEqual(server.store.find_profile("Ali").id, 1)

        # in the lobby a malformed payload gives INVALID_PAYLOAD and the
        # connection stays usable for the next request
        version = game.version
        rid = c0.send("BUILD_ROAD", {})
        err = c0.expect_error(rid, "INVALID_PAYLOAD")
        self.assertEqual(err["requestId"], rid)
        self.assertEqual(game.version, version)
        rid = c0.send("NOPE")
        c0.expect_error(rid, "UNKNOWN_MESSAGE")
        rid = c0.send("GET_STATE", {})
        ack = c0.expect_ack(rid)
        self.assertEqual(ack["data"]["phase"], LOBBY)
        self.assertEqual(ack["data"]["you"]["name"], "Ali")
        self.assertEqual(ack["version"], version)

        # duplicate names are refused without creating a seat
        dup = self.connect(server, "dup")
        rid = dup.send("JOIN", {"name": "Ali"})
        dup.expect_error(rid, "DUPLICATE_NAME")
        self.assertEqual(len(game.players), 1)
        self.assertEqual(dup.send("JOIN", {"name": "Sara"}), "dup-2")
        welcome_sara = dup.expect(
            lambda m: m.get("type") == "WELCOME" and m.get("requestId") == "dup-2")
        self.assertEqual(welcome_sara["playerId"], 1)
        self.assertEqual(welcome_sara["profile"]["id"], 2)

        # a lobby player who disconnects leaves the seat reclaimable by name:
        # joining again reclaims the same player id and token (not a new seat)
        old_token = welcome["token"]
        c0.close()
        self.wait_until(lambda: not game.players[0].connected, 3.0,
                        "player 0 to be marked disconnected")
        c0b = self.connect(server, "c0b")
        welcome_again = self.join(c0b, "Ali")
        self.assertEqual(welcome_again["playerId"], 0)
        self.assertEqual(welcome_again["token"], old_token)
        self.assertEqual(welcome_again["profile"]["id"], 1)
        self.assertTrue(game.players[0].connected)
        self.assertEqual(len(game.players), 2)

        # third player: still in the lobby
        c2 = self.connect(server, "p2")
        self.assertEqual(self.join(c2, "Reza")["playerId"], 2)
        self.assertEqual(game.phase, LOBBY)
        self.assertFalse(any(m.get("type") == "STATE_UPDATE"
                             and m["state"].get("phase") == SETUP_FORWARD
                             for m in c0b.inbox))

        # fourth player fills the table -> the match starts automatically
        c3 = self.connect(server, "p3")
        welcome_mina = self.join(c3, "Mina")
        self.assertEqual(welcome_mina["playerId"], 3)
        self.assertTrue(self.wait_until(lambda: game.phase == SETUP_FORWARD, 3.0,
                                        "game to enter SETUP_FORWARD"))
        state = c0b.expect_state(lambda st: st["phase"] == SETUP_FORWARD)
        self.assertEqual(state["currentPlayer"], game.turn_order[0])
        self.assertEqual(len(state["players"]), 4)
        self.assertEqual(state["turnNo"], 0)
        self.assertEqual(state["you"]["id"], 0)
        self.assertEqual(state["you"]["pieces"]["settlements"], SETTLEMENTS_PER_PLAYER)
        self.assertEqual(state["board"]["robberTile"],
                         next(t.id for t in game.board.tiles if t.type == "desert"))
        # every client got the started state
        c3.expect_state(lambda st: st["phase"] == SETUP_FORWARD)
        c2.expect_state(lambda st: st["phase"] == SETUP_FORWARD)

        # nobody can join after the start
        late = self.connect(server, "late")
        rid = late.send("JOIN", {"name": "Late"})
        late.expect_error(rid, "GAME_ALREADY_STARTED")
        self.assertEqual(len(game.players), 4)

        # random turn order is a permutation of 0..3 and setup order is a snake
        self.assertEqual(sorted(game.turn_order), [0, 1, 2, 3])

    def test_three_player_game_starts_after_three_joins(self):
        server = self.start_server(num_players=3, seed=9)
        game = server.game
        clients = []
        for index, name in enumerate(("Ali", "Sara", "Reza")):
            client = self.connect(server, f"c{index}")
            welcome = self.join(client, name)
            self.assertEqual(welcome["numPlayers"], 3)
            clients.append(client)
            if index < 2:
                self.assertEqual(game.phase, LOBBY)
                self.assertEqual(len(game.players), index + 1)
        self.wait_until(lambda: game.phase == SETUP_FORWARD, 3.0, "3p setup start")
        self.assertEqual(len(game.players), 3)
        self.complete_setup(server, clients)
        self.assertEqual(game.phase, WAIT_ROLL)
        self.assertEqual(game.turn_no, 1)
        self.assertEqual(
            sum(1 for v in game.board.vertices if v.building is not None), 6)
        self.assertEqual(
            sum(1 for e in game.board.edges if e.owner is not None), 6)


# ====================================================================== #
# full setup, dice, turns and idempotency
# ====================================================================== #
class SetupAndTurnTests(IntegrationTestBase):
    def test_snake_setup_dice_turns_and_idempotent_requests(self):
        server = self.start_server(num_players=4, seed=11)
        game = server.game
        names = ["Ali", "Sara", "Reza", "Mina"]
        clients, welcomes = self.join_all(server, names)
        tokens = [welcome["token"] for welcome in welcomes]
        self.assertEqual(tokens, [game.players[i].token for i in range(4)])
        self.assertEqual(len(set(tokens)), 4)

        self.wait_until(lambda: game.phase == SETUP_FORWARD, 3.0, "setup start")
        order = list(game.turn_order)
        expected_sequence = order + list(reversed(order))
        actual_sequence = []
        deadline = time.time() + 10
        while game.phase in (SETUP_FORWARD, SETUP_REVERSE):
            self.assertLess(time.time(), deadline, "setup timed out")
            expected_phase = (SETUP_FORWARD if len(actual_sequence) < 4
                              else SETUP_REVERSE)
            self.assertEqual(game.phase, expected_phase)
            pid = game.current_player()
            actual_sequence.append(pid)
            # a wrong player's setup placement is rejected...
            wrong = (pid + 1) % 4
            choice = pick_setup(game.state_for(pid))
            rid = clients[wrong].send("PLACE_INITIAL",
                                      {"vertexId": choice[0], "edgeId": choice[1]})
            clients[wrong].expect_error(rid, "NOT_YOUR_TURN")
            self.assertEqual(game.current_player(), pid)
            # ...and the right player's placement is accepted
            rid = clients[pid].send("PLACE_INITIAL",
                                    {"vertexId": choice[0], "edgeId": choice[1]})
            ack = clients[pid].expect_ack(rid)
            self.assertIsNone(ack["data"])
        self.assertEqual(actual_sequence, expected_sequence)
        # forward visits the order, reverse mirrors it (snake draft)
        self.assertEqual(actual_sequence[:4], order)
        self.assertEqual(actual_sequence[4:], list(reversed(order)))
        self.assertEqual(game.turn_no, 1)
        self.assertEqual(game.current_player(), order[0])
        self.assertEqual(game.phase, WAIT_ROLL)
        for player in game.players:
            self.assertEqual(player.roads_left, ROADS_PER_PLAYER - 2)
            self.assertEqual(player.settlements_left, SETTLEMENTS_PER_PLAYER - 2)
            self.assertEqual(player.cities_left, CITIES_PER_PLAYER)
            # every card the player owns comes from the bank
            state_pid = game.state_for(player.id)
            self.assertEqual(state_pid["you"]["resources"], player.resources)
            self.assertLessEqual(sum(player.resources), 6)
        self.assertEqual(
            sum(1 for vertex in game.board.vertices if vertex.building), 8)
        self.assertEqual(sum(1 for edge in game.board.edges if edge.owner is not None), 8)

        current = game.current_player()
        other = (current + 1) % 4
        # only the current player may roll, and only in WAIT_ROLL
        rid = clients[other].send("ROLL_DICE")
        clients[other].expect_error(rid, "NOT_YOUR_TURN")
        rid = clients[current].send("END_TURN")
        clients[current].expect_error(rid, "WRONG_PHASE")

        # deterministic dice: 2 + 3 = 5
        game.rng = FixedRng([2, 3])
        rid = clients[current].send("ROLL_DICE")
        ack = clients[current].expect_ack(rid)
        self.assertEqual(ack["data"], {"d1": 2, "d2": 3, "total": 5})
        self.assertEqual(ack["version"], game.version)
        self.assertEqual(game.phase, ACTION)
        self.assertEqual(game.dice, {"d1": 2, "d2": 3, "total": 5})
        state = clients[current].expect_state(lambda st: st["phase"] == ACTION)
        self.assertEqual(state["dice"], {"d1": 2, "d2": 3, "total": 5})

        # ---- duplicate mutating requestId: cached ACK, no second execution --
        version_after_roll = game.version
        events_after_roll = game.events.size()
        dice_after_roll = dict(game.dice)
        # resending the very same requestId must resend the original ACK even
        # though re-executing ROLL_DICE in ACTION would now fail
        rid_dup = clients[current].send("ROLL_DICE", request_id=rid)
        self.assertEqual(rid_dup, rid)
        duplicate_ack = clients[current].expect_ack(rid)
        self.assertEqual(duplicate_ack, ack)
        self.assertEqual(game.version, version_after_roll)
        self.assertEqual(game.events.size(), events_after_roll)
        self.assertEqual(game.dice, dice_after_roll)
        self.assertEqual(game.phase, ACTION)

        # the same requestId with different content is still served from cache
        rid_dup2 = clients[current].send("END_TURN", {}, request_id=rid)
        cached = clients[current].expect(
            lambda m: m.get("type") == "ACK" and m.get("requestId") == rid_dup2)
        self.assertEqual(cached, ack)
        self.assertEqual(game.current_player(), current)

        # ---- failed requests are cached too, and change nothing ------------
        bad_edge = next(edge.id for edge in game.board.edges
                        if edge.owner is None and not game._road_connected(current, edge))
        version_before = game.version
        events_before = game.events.size()
        rid_fail = clients[current].send("BUILD_ROAD", {"edgeId": bad_edge},
                                         request_id=f"{current}-bad-road")
        error = clients[current].expect_error(rid_fail)
        self.assertEqual(error["code"], "NOT_CONNECTED")
        self.assertEqual(game.version, version_before)
        self.assertEqual(game.events.size(), events_before)
        self.assertIsNone(game.board.edges[bad_edge].owner)

        # resend under the same id with a different (malformed) body: the
        # original ERROR comes back from the cache without validation again
        clients[current].send("BUILD_ROAD", {}, request_id=rid_fail)
        cached_error = clients[current].expect_error(rid_fail)
        self.assertEqual(cached_error, error)
        self.assertEqual(game.version, version_before)
        self.assertEqual(game.events.size(), events_before)

        # ---- a different player is not blocked by another session's cache --
        rid_other = clients[other].send("BUILD_ROAD", {"edgeId": bad_edge})
        clients[other].expect(lambda m: m.get("type") == "ERROR"
                              and m.get("requestId") == rid_other
                              and m.get("code") == "NOT_YOUR_TURN")

        # ---- end turn rotates the current player and opens a new turn ------
        rid = clients[current].send("END_TURN")
        ack = clients[current].expect_ack(rid)
        self.assertEqual(ack["version"], game.version)
        self.assertEqual(game.current_player(), order[1])
        self.assertEqual(game.turn_no, 2)
        self.assertEqual(game.phase, WAIT_ROLL)
        self.assertIsNone(game.dice)
        state = clients[order[1]].expect_state(
            lambda st: st["turnNo"] == 2 and st["currentPlayer"] == order[1])
        self.assertEqual(state["phase"], WAIT_ROLL)


# ====================================================================== #
# disconnect, pause, reconnect and watchdog
# ====================================================================== #
class ConnectionLifecycleTests(IntegrationTestBase):
    def test_disconnect_pauses_and_reconnect_resumes_when_all_back(self):
        server = self.start_server(num_players=4, seed=13, pause_timeout=30.0)
        game = server.game
        names = ["Ali", "Sara", "Reza", "Mina"]
        clients, welcomes = self.join_all(server, names)
        tokens = [w["token"] for w in welcomes]
        self.wait_until(lambda: game.phase == SETUP_FORWARD, 3.0, "setup start")
        self.complete_setup(server, clients)
        self.assertEqual(game.phase, WAIT_ROLL)
        resume_phase = game.phase

        # two players drop their connections; the game pauses once
        clients[1].close()
        self.wait_until(lambda: not game.players[1].connected, 3.0, "p1 offline")
        self.wait_until(lambda: game.phase == PAUSED, 3.0, "game paused")
        version_paused = game.version
        self.assertEqual(game._resume_phase, resume_phase)
        self.assertIsNotNone(game.paused_at)
        state = clients[0].expect_state(lambda st: st["phase"] == PAUSED)
        self.assertEqual(state["version"], version_paused)
        clients[0].expect(lambda m: m.get("type") == "EVENT_LOG"
                          and m["event"]["type"] == "PAUSED")

        clients[2].close()
        self.wait_until(lambda: not game.players[2].connected, 3.0, "p2 offline")
        self.assertEqual(game.phase, PAUSED)
        self.assertEqual(game.version, version_paused)  # second pause is a no-op
        self.assertIsNotNone(game.paused_at)

        # nothing may mutate the game while paused
        rid = clients[0].send("END_TURN")
        clients[0].expect_error(rid, "WRONG_PHASE")
        rid = clients[0].send("BUILD_ROAD", {"edgeId": 0})
        clients[0].expect_error(rid, "WRONG_PHASE")

        # ---- reconnect player 1: bad credentials first ----------------------
        p1 = self.connect(server, "p1-new")
        rid = p1.send("RECONNECT", {"playerId": 1, "token": "not-the-token"})
        p1.expect_error(rid, "BAD_TOKEN")
        rid = p1.send("RECONNECT", {"playerId": 9, "token": tokens[1]})
        p1.expect_error(rid, "UNKNOWN_PLAYER")
        rid = p1.send("RECONNECT", {"playerId": "1", "token": tokens[1]})
        p1.expect_error(rid, "UNKNOWN_PLAYER")
        rid = p1.send("RECONNECT", {"token": tokens[1]})
        p1.expect_error(rid, "UNKNOWN_PLAYER")
        self.assertEqual(game.phase, PAUSED)

        rid = p1.send("RECONNECT", {"playerId": 1, "token": tokens[1]})
        welcome = p1.expect(lambda m: m.get("type") == "WELCOME"
                            and m.get("requestId") == rid)
        self.assertEqual(welcome["playerId"], 1)
        self.assertEqual(welcome["token"], tokens[1])
        self.assertEqual(welcome["gameId"], game.game_id)
        self.assertTrue(welcome["reconnected"])
        self.assertEqual(welcome["profile"]["name"], "Sara")
        self.assertEqual(server.sessions[1].name, "Sara")
        self.assertEqual(server.sessions[1].sock.getpeername(), p1.sock.getsockname())
        self.assertTrue(game.players[1].connected)
        # player 2 is still offline: the game must stay paused
        time.sleep(0.1)
        self.assertEqual(game.phase, PAUSED)
        p1.expect_state(lambda st: st["phase"] == PAUSED)

        # ---- second player reconnects -> the match resumes exactly once -----
        p2 = self.connect(server, "p2-new")
        rid = p2.send("RECONNECT", {"playerId": 2, "token": tokens[2]})
        welcome2 = p2.expect(lambda m: m.get("type") == "WELCOME"
                             and m.get("requestId") == rid)
        self.assertTrue(welcome2["reconnected"])
        self.assertEqual(welcome2["playerId"], 2)
        self.wait_until(lambda: game.phase == resume_phase, 3.0, "game resumed")
        self.assertIsNone(game.paused_at)
        state = p1.expect_state(lambda st: st["phase"] == resume_phase)
        self.assertEqual(state["currentPlayer"], game.current_player())
        p2.expect_state(lambda st: st["phase"] == resume_phase)
        clients[0].expect_state(lambda st: st["phase"] == resume_phase)
        clients[0].expect(lambda m: m.get("type") == "EVENT_LOG"
                          and m["event"]["type"] == "RESUMED")

        # ---- the resumed match is playable again -----------------------------
        active = [clients[0], p1, p2, clients[3]]
        current = game.current_player()
        game.rng = FixedRng([3, 4])
        rid = active[current].send("ROLL_DICE")
        ack = active[current].expect_ack(rid)
        self.assertEqual(ack["data"], {"d1": 3, "d2": 4, "total": 7})
        # 3 + 4 = 7: nobody has more than 7 cards right after setup, so the
        # server goes straight to the robber phase
        self.assertEqual(game.dice["total"], 7)
        self.assertIn(game.phase, ("ROBBER", "DISCARD"))

        # a stale socket closing later must not kick the reconnected session
        class StaleSession:
            player_id = 1
            alive = True

        session_before_stale = server.sessions[1]
        version_before_stale = game.version
        server._handle_disconnect(StaleSession())
        self.assertIn(1, server.sessions)
        self.assertIs(server.sessions[1], session_before_stale)
        self.assertTrue(game.players[1].connected)
        self.assertNotEqual(game.phase, PAUSED)
        self.assertEqual(game.version, version_before_stale)

    def test_pause_timeout_aborts_without_recording_a_match(self):
        server = self.start_server(num_players=4, seed=17, pause_timeout=0.5)
        game = server.game
        names = ["Ali", "Sara", "Reza", "Mina"]
        clients, _ = self.join_all(server, names)
        self.wait_until(lambda: game.phase == SETUP_FORWARD, 3.0, "setup start")
        self.complete_setup(server, clients)
        self.assertEqual(game.phase, WAIT_ROLL)

        clients[1].close()
        self.wait_until(lambda: game.phase == PAUSED, 3.0, "game paused")
        clients[0].expect(lambda m: m.get("type") == "EVENT_LOG"
                          and m["event"]["type"] == "PAUSED")

        # watchdog fires within a few seconds and aborts the paused match
        finished = clients[0].expect(
            lambda m: m.get("type") == "MATCH_FINISHED", timeout=6.0,
            desc="MATCH_FINISHED after pause timeout")
        self.assertTrue(finished["aborted"])
        self.assertEqual(finished["result"], {})
        self.assertTrue(finished["leaderboard"])
        self.assertEqual(game.phase, FINISHED)
        self.assertIsNone(game.winner)
        self.assertIsNone(game.match_result)
        self.assertTrue(server.match_recorded)
        self.assertEqual(server.store.matches.size(), 0)

        # the abort is broadcast to every remaining player and logged
        clients[2].expect(lambda m: m.get("type") == "MATCH_FINISHED"
                          and m.get("aborted") is True, timeout=3.0)
        clients[0].expect(lambda m: m.get("type") == "EVENT_LOG"
                          and m["event"]["type"] == "ABORTED")
        state = clients[0].expect_state(lambda st: st["phase"] == FINISHED)
        self.assertIsNone(state["winner"])
        self.assertEqual(state["you"]["id"], 0)

        # the finished/aborted game refuses mutations and has no stored result
        rid = clients[0].send("END_TURN")
        clients[0].expect_error(rid, "WRONG_PHASE")
        rid = clients[0].send("GET_STATE", {})
        ack = clients[0].expect_ack(rid)
        self.assertEqual(ack["data"]["phase"], FINISHED)
        self.assertIsNone(ack["data"]["winner"])
        time.sleep(0.2)
        self.assertEqual(server.store.matches.size(), 0)
        self.assertEqual(server.store.profiles.size(), 4)
        for profile in server.store.profiles.values():
            self.assertEqual((profile.matches, profile.wins, profile.total_points),
                             (0, 0, 0))


# ====================================================================== #
# victory, hidden info, store queries and restart persistence
# ====================================================================== #
class MatchFinishAndPersistenceTests(IntegrationTestBase):
    def test_win_by_buying_vp_card_queries_and_restart_persistence(self):
        names = ["Ali", "Sara", "Reza", "Mina"]
        server = self.start_server(num_players=4, seed=21)
        game = server.game
        clients, _ = self.join_all(server, names)
        self.wait_until(lambda: game.phase == SETUP_FORWARD, 3.0, "setup start")
        self.complete_setup(server, clients)

        # white-box: put player 0 at 9 VP with resources + deck top for the win
        self.patch_near_win_for_player0(server)
        self.assertEqual(server.store.matches.size(), 0)

        rid = clients[0].send("BUY_CARD")
        ack = clients[0].expect_ack(rid)
        self.assertEqual(ack["data"], {"card": "victory_point"})
        self.assertEqual(ack["version"], game.version)

        # the private detail goes only to the buyer; the public event is vague
        detail = clients[0].expect(lambda m: m.get("type") == "EVENT_LOG"
                                   and m["event"]["type"] == "BUY_CARD_DETAIL")
        self.assertFalse(detail["event"]["public"])
        self.assertEqual(detail["event"]["recipients"], [0])
        self.assertEqual(detail["event"]["data"], {"card": "victory_point"})
        public_buy = clients[0].expect(lambda m: m.get("type") == "EVENT_LOG"
                                       and m["event"]["type"] == "BUY_CARD")
        self.assertTrue(public_buy["event"]["public"])
        self.assertNotIn("card", public_buy["event"]["data"])
        clients[0].expect(lambda m: m.get("type") == "EVENT_LOG"
                          and m["event"]["type"] == "VICTORY")

        state0 = clients[0].expect_state(lambda st: st["phase"] == FINISHED)
        self.assertEqual(state0["winner"], 0)
        self.assertEqual(state0["you"]["vpTotal"], WIN_POINTS)
        self.assertEqual(len(state0["you"]["devCards"]), 3)
        self.assertTrue(all(card["type"] == "victory_point"
                            for card in state0["you"]["devCards"]))
        self.assertEqual(state0["players"][0]["publicVp"], 7)
        self.assertEqual(game.phase, FINISHED)
        self.assertEqual(game.winner, 0)

        finished = clients[0].expect(lambda m: m.get("type") == "MATCH_FINISHED")
        self.assertFalse(finished["aborted"])
        result = finished["result"]
        self.assertEqual(result["matchId"], game.game_id)
        self.assertEqual(result["winner"], 0)
        self.assertEqual(result["participants"], [0, 1, 2, 3])
        self.assertEqual(result["finalPoints"],
                         {"0": 10, "1": 0, "2": 0, "3": 0})
        self.assertEqual(result["names"],
                         {"0": "Ali", "1": "Sara", "2": "Reza", "3": "Mina"})
        self.assertEqual(result["turnCount"], 5)
        self.assertEqual(result["tradeCount"], 2)
        self.assertEqual(result["duration"], result["endTime"] - result["startTime"])
        self.assertEqual(len(finished["leaderboard"]), 4)
        top = finished["leaderboard"][0]
        self.assertEqual(top["rank"], 1)
        self.assertEqual(top["profile"]["name"], "Ali")
        self.assertEqual((top["profile"]["wins"], top["profile"]["totalPoints"],
                          top["profile"]["matches"]), (1, 10, 1))

        # the other players also get the finish message, but never the private
        # BUY_CARD_DETAIL event and never player 0's hidden card
        finished1 = clients[1].expect(lambda m: m.get("type") == "MATCH_FINISHED")
        self.assertEqual(finished1["result"], result)
        state1 = clients[1].expect_state(lambda st: st["phase"] == FINISHED)
        self.assertEqual(state1["you"]["id"], 1)
        self.assertEqual(state1["players"][0]["publicVp"], 7)
        self.assertNotIn("vpTotal", state1["players"][0])
        self.assertNotIn("victory_point", json.dumps(state1, ensure_ascii=False))
        self.assertNotIn("victory_point", json.dumps(finished1, ensure_ascii=False))
        self.assertFalse(any(m.get("type") == "EVENT_LOG"
                             and m["event"]["type"] == "BUY_CARD_DETAIL"
                             for m in clients[1].inbox))

        # the match is recorded exactly once in the store
        self.assertTrue(server.match_recorded)
        self.assertEqual(server.store.matches.size(), 1)
        for pid, name in enumerate(names):
            profile = server.store.find_profile(name)
            self.assertEqual(profile.matches, 1)
            self.assertEqual(profile.wins, 1 if pid == 0 else 0)
            self.assertEqual(profile.total_points, 10 if pid == 0 else 0)
        self.assertEqual(server.store.matches[0].names, dict(enumerate(names)))

        # mutations after the finish are rejected
        rid = clients[0].send("END_TURN")
        clients[0].expect_error(rid, "WRONG_PHASE")

        # ---- query messages through the protocol ----------------------------
        rid = clients[0].send("LEADERBOARD", {"k": 10})
        board = clients[0].expect_ack(rid)
        self.assertEqual([e["profile"]["name"] for e in board["data"]],
                         ["Ali", "Sara", "Reza", "Mina"])
        self.assertEqual([e["rank"] for e in board["data"]], [1, 2, 3, 4])
        self.assertEqual(board["data"][0]["profile"]["wins"], 1)

        rid = clients[0].send("LEADERBOARD", {"k": 2})
        self.assertEqual(len(clients[0].expect_ack(rid)["data"]), 2)
        rid = clients[0].send("LEADERBOARD", {"minWins": 1})
        top_only = clients[0].expect_ack(rid)["data"]
        self.assertEqual([e["profile"]["name"] for e in top_only], ["Ali"])
        self.assertEqual(top_only[0]["rank"], 1)

        rid = clients[0].send("REPORT", {"criterion": "end"})
        rows = clients[0].expect_ack(rid)["data"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["matchId"], game.game_id)
        self.assertEqual(rows[0]["finalPoints"], {"0": 10, "1": 0, "2": 0, "3": 0})
        self.assertEqual(rows[0]["names"]["0"], "Ali")
        rid = clients[0].send("REPORT", {"criterion": "duration", "start": 0, "end": 3600})
        self.assertEqual(len(clients[0].expect_ack(rid)["data"]), 1)
        rid = clients[0].send("REPORT", {"criterion": "end", "start": 1e12})
        self.assertEqual(clients[0].expect_ack(rid)["data"], [])

        rid = clients[0].send("PROFILE", {"key": "Ali"})
        self.assertEqual(clients[0].expect_ack(rid)["data"]["wins"], 1)
        rid = clients[0].send("PROFILE", {"key": 1})
        profile_by_id = clients[0].expect_ack(rid)["data"]
        self.assertEqual(profile_by_id["name"], "Ali")
        self.assertEqual(profile_by_id["totalPoints"], 10)
        rid = clients[0].send("PROFILE", {"key": 99})
        clients[0].expect_error(rid, "PROFILE_NOT_FOUND")
        rid = clients[0].send("PROFILE", {"key": "Nobody"})
        clients[0].expect_error(rid, "PROFILE_NOT_FOUND")

        rid = clients[0].send("GET_STATE")
        final_state = clients[0].expect_ack(rid)["data"]
        self.assertEqual(final_state["phase"], FINISHED)
        self.assertEqual(final_state["you"]["vpTotal"], 10)
        rid = clients[1].send("GET_STATE")
        other_state = clients[1].expect_ack(rid)["data"]
        self.assertNotIn("victory_point", json.dumps(other_state, ensure_ascii=False))

        # ---- restart: a new server process loads profiles, ranking, matches --
        server2 = self.start_server(num_players=4, seed=99, subdir="data")
        self.assertEqual(server2.store.matches.size(), 1)
        self.assertEqual(server2.store.profiles.size(), 4)
        restored = server2.store.find_profile("Ali")
        self.assertEqual((restored.wins, restored.matches, restored.total_points),
                         (1, 1, 10))
        self.assertEqual(server2.store.leaderboard()[0]["profile"]["name"], "Ali")
        self.assertEqual(server2.store.matches[0].match_id, game.game_id)
        self.assertEqual(server2.store.matches[0].final_points[0], 10)
        self.assertEqual(server2.store.matches[0].names[0], "Ali")

        # and serves the restored data to a new client joining after restart
        again = self.connect(server2, "again")
        welcome = self.join(again, "Ali")
        self.assertEqual(welcome["playerId"], 0)
        self.assertEqual(welcome["profile"]["wins"], 1)
        self.assertEqual(welcome["profile"]["matches"], 1)
        self.assertEqual(welcome["profile"]["totalPoints"], 10)
        rid = again.send("LEADERBOARD", {"k": 5})
        entries = again.expect_ack(rid)["data"]
        self.assertEqual(entries[0]["profile"]["name"], "Ali")
        self.assertEqual(entries[0]["rank"], 1)
        rid = again.send("REPORT", {"criterion": "end"})
        rows = again.expect_ack(rid)["data"]
        self.assertEqual([row["matchId"] for row in rows], [game.game_id])
        # a fresh game on the restarted server starts its own lobby phase
        self.assertEqual(server2.game.phase, LOBBY)
        self.assertNotEqual(server2.game.game_id, game.game_id)
        rid = again.send("GET_STATE")
        self.assertEqual(again.expect_ack(rid)["data"]["phase"], LOBBY)


if __name__ == "__main__":
    unittest.main()
