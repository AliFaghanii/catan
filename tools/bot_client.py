"""A simple rule-abiding bot client.

It is used by the automated integration test (and is handy for demoing the
server without opening four GUI windows).
"""

import os
import random
import socket
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.protocol import LineReader, encode  # noqa: E402

WOOD, BRICK, WHEAT, WOOL, ORE = 0, 1, 2, 3, 4


def _cost_ok(resources, cost):
    return all(resources[r] >= amount for r, amount in cost.items())


def pick_setup(state):
    board = state["board"]
    blocked = set()
    for vertex in board["vertices"]:
        if vertex["building"]:
            blocked.add(vertex["id"])
            blocked.update(vertex["neighbors"])
    for vertex in board["vertices"]:
        if vertex["id"] in blocked:
            continue
        for edge in board["edges"]:
            if edge["owner"] is None and vertex["id"] in (edge["a"], edge["b"]):
                return vertex["id"], edge["id"]
    return None


def my_network(state, pid):
    vertices = state["board"]["vertices"]
    edges = state["board"]["edges"]
    owned_vertices = {v["id"] for v in vertices
                      if v["building"] and v["building"]["owner"] == pid}
    owned_edge_ends = set()
    for edge in edges:
        if edge["owner"] == pid:
            owned_edge_ends.add(edge["a"])
            owned_edge_ends.add(edge["b"])
    return owned_vertices, owned_edge_ends


def free_vertex_ok(state, vid):
    vertices = state["board"]["vertices"]
    if vertices[vid]["building"]:
        return False
    return all(vertices[n]["building"] is None for n in vertices[vid]["neighbors"])


def pick_connected_edge(state, pid):
    vertices = state["board"]["vertices"]
    owned_vertices, owned_edge_ends = my_network(state, pid)
    for edge in state["board"]["edges"]:
        if edge["owner"] is not None:
            continue
        for vid in (edge["a"], edge["b"]):
            building = vertices[vid]["building"]
            if building and building["owner"] != pid:
                continue
            if vid in owned_vertices or vid in owned_edge_ends:
                return edge["id"]
    return None


def pick_affordable_edge(state, pid, resources):
    """First connected free edge whose wood/brick weight we can pay."""
    vertices = state["board"]["vertices"]
    owned_vertices, owned_edge_ends = my_network(state, pid)
    for edge in state["board"]["edges"]:
        if edge["owner"] is not None:
            continue
        weight = edge.get("weight", 1)
        if resources[WOOD] < weight or resources[BRICK] < weight:
            continue
        for vid in (edge["a"], edge["b"]):
            building = vertices[vid]["building"]
            if building and building["owner"] != pid:
                continue
            if vid in owned_vertices or vid in owned_edge_ends:
                return edge["id"]
    return None


def pick_settlement_vertex(state, pid):
    vertices = state["board"]["vertices"]
    owned_vertices, owned_edge_ends = my_network(state, pid)
    for vertex in vertices:
        vid = vertex["id"]
        if not free_vertex_ok(state, vid):
            continue
        if vid in owned_vertices or vid in owned_edge_ends:
            return vid
    return None


def pick_city_vertex(state, pid):
    for vertex in state["board"]["vertices"]:
        building = vertex["building"]
        if building and building["owner"] == pid and building["type"] == "settlement":
            return vertex["id"]
    return None


def pick_robber_tile(state, pid):
    board = state["board"]
    current = board["robberTile"]
    candidates = []
    for tile in board["tiles"]:
        if tile["id"] == current:
            continue
        score = 0
        for vid in tile["vertices"]:
            building = board["vertices"][vid]["building"]
            if building and building["owner"] != pid:
                score += 2
        candidates.append((score, tile["id"]))
    if not candidates:
        return (current + 1) % len(board["tiles"])
    candidates.sort(key=lambda item: -item[0])
    top = [tid for score, tid in candidates if score == candidates[0][0]]
    return top[0]


def robber_victim(state, pid, tile_id):
    board = state["board"]
    tile = board["tiles"][tile_id]
    for vid in tile["vertices"]:
        building = board["vertices"][vid]["building"]
        if building and building["owner"] != pid:
            owner = building["owner"]
            for player in state["players"]:
                if player["id"] == owner and player["resourceCount"] > 0:
                    return owner
    return None


class Bot:
    def __init__(self, host, port, name, delay=0.01, seed=0, verbose=False):
        self.host = host
        self.port = port
        self.name = name
        self.delay = delay
        self.rng = random.Random(seed)
        self.verbose = verbose
        self.sock = None
        self.reader = LineReader()
        self.player_id = None
        self.token = None
        self.state = None
        self.finished = False
        self.errors = []
        self.request_seq = 0
        self.lock = threading.Lock()
        self.thread = None
        self._stop = threading.Event()

    # ------------------------------------------------------------------ #
    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        self.sock.settimeout(None)
        self.thread = threading.Thread(target=self._read_loop, daemon=True)
        self.thread.start()
        self.send("JOIN", {"name": self.name})
        return self

    def close(self):
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass

    def send(self, msg_type, payload=None):
        with self.lock:
            self.request_seq += 1
            request_id = f"{self.name}-{self.request_seq}"
            message = {"type": msg_type, "requestId": request_id}
            if payload is not None:
                message["payload"] = payload
            try:
                self.sock.sendall(encode(message))
            except OSError:
                self._stop.set()

    # ------------------------------------------------------------------ #
    def _read_loop(self):
        while not self._stop.is_set():
            try:
                chunk = self.sock.recv(8192)
            except OSError:
                break
            if not chunk:
                break
            for message in self.reader.feed(chunk):
                try:
                    self._handle(message)
                except Exception as error:  # keep the bot alive
                    self.errors.append(f"handler: {error}")
        self._stop.set()

    def _handle(self, message):
        mtype = message.get("type")
        if mtype == "WELCOME":
            self.player_id = message["playerId"]
            self.token = message["token"]
        elif mtype == "STATE_UPDATE":
            self.state = message["state"]
            self._maybe_act()
        elif mtype == "ERROR":
            self.errors.append(f"{message.get('code')}: {message.get('message')}")
            self._fallback(message)
        elif mtype == "MATCH_FINISHED":
            self.finished = True

    # ------------------------------------------------------------------ #
    def _fallback(self, message):
        """Recovery path after a rejected request: always make legal progress."""
        if self.state is None:
            return
        state = self.state
        phase = state["phase"]
        pid = self.player_id
        current = state.get("currentPlayer")

        if phase in ("SETUP_FORWARD", "SETUP_REVERSE"):
            if current == pid:
                choice = pick_setup(state)
                if choice:
                    self.send("PLACE_INITIAL", {"vertexId": choice[0], "edgeId": choice[1]})
            return

        if phase == "WAIT_ROLL":
            if current == pid:
                self.send("ROLL_DICE")
            return

        if phase == "DISCARD":
            required = state.get("discardPending", {}).get(pid)
            if required is None:
                required = state.get("discardPending", {}).get(str(pid))
            if required:
                self._discard(required)
            return

        if phase == "ROBBER":
            if current == pid:
                self._robber_safe()
            return

        if phase == "ACTION":
            if current == pid:
                self.send("END_TURN")
            return

        if phase == "CARD_PENDING":
            if current == pid:
                self._card_safe(state)
            return

        if phase == "TRADE_PENDING":
            trade = state.get("pendingTrade")
            if trade and (trade["receiver"] == pid or trade["proposer"] == pid):
                self.send("REJECT_TRADE" if trade["receiver"] == pid else "CANCEL_TRADE",
                          {"tradeId": trade["id"]})

    def _robber_safe(self):
        state = self.state
        tiles = state["board"]["tiles"]
        current = state["board"]["robberTile"]
        tile = (current + 1) % len(tiles)
        self.send("MOVE_ROBBER", {"tileId": tile, "victimId": None})

    def _card_safe(self, state):
        card = state.get("pendingCard")
        pid = self.player_id
        if card == "knight":
            self._robber_safe()
        elif card == "road_building":
            eid = pick_connected_edge(state, pid)
            if (eid is not None and state.get("freeRoadsLeft", 0) > 0
                    and state["you"]["pieces"]["roads"] > 0):
                self.send("BUILD_ROAD", {"edgeId": eid})
            else:
                self.send("END_CARD_EFFECT")
        elif card == "year_of_plenty":
            bank = state.get("bank", [0] * 5)
            vector = [0] * 5
            need = 2
            for resource in range(5):
                take = min(need, bank[resource])
                vector[resource] = take
                need -= take
                if need == 0:
                    break
            self.send("CHOOSE_RESOURCES", {"resources": vector})
        elif card == "monopoly":
            self.send("CHOOSE_RESOURCE", {"resource": WOOD})
        else:
            self.send("END_CARD_EFFECT")

    # ------------------------------------------------------------------ #
    def _maybe_act(self):
        if self.delay:
            time.sleep(self.delay)
        state = self.state
        if state is None or self.finished:
            return
        phase = state["phase"]
        pid = self.player_id
        current = state.get("currentPlayer")

        if phase in ("SETUP_FORWARD", "SETUP_REVERSE"):
            if current == pid:
                choice = pick_setup(state)
                if choice:
                    self.send("PLACE_INITIAL", {"vertexId": choice[0], "edgeId": choice[1]})

        elif phase == "WAIT_ROLL":
            if current == pid:
                self.send("ROLL_DICE")

        elif phase == "DISCARD":
            required = state.get("discardPending", {}).get(str(pid))
            if required is None:
                required = state.get("discardPending", {}).get(pid)
            if required:
                self._discard(required)

        elif phase == "ROBBER":
            if current == pid:
                tile = pick_robber_tile(state, pid)
                victim = robber_victim(state, pid, tile)
                self.send("MOVE_ROBBER", {"tileId": tile, "victimId": victim})

        elif phase == "ACTION":
            if current == pid:
                self._action_phase(state)

        elif phase == "CARD_PENDING":
            if current == pid:
                self._card_phase(state)

        elif phase == "TRADE_PENDING":
            trade = state.get("pendingTrade")
            if trade and trade["receiver"] == pid:
                if self.rng.random() < 0.5:
                    self.send("ACCEPT_TRADE", {"tradeId": trade["id"]})
                else:
                    self.send("REJECT_TRADE", {"tradeId": trade["id"]})

    def _discard(self, required):
        resources = list(self.state["you"]["resources"])
        vector = [0] * 5
        left = required
        for resource in range(5):
            take = min(left, resources[resource])
            vector[resource] = take
            left -= take
        self.send("DISCARD", {"resources": vector})

    def _action_phase(self, state):
        pid = self.player_id
        you = state["you"]
        resources = you["resources"]
        pieces = you["pieces"]

        # play a development card when possible
        if you.get("cardsPlayedThisTurn", 0) == 0:
            for card in you["devCards"]:
                if (card["type"] in ("knight", "road_building", "year_of_plenty", "monopoly")
                        and card["turnBought"] < state["turnNo"]):
                    if (card["type"] == "road_building"
                            and (pieces["roads"] <= 0
                                 or pick_connected_edge(state, pid) is None)):
                        continue
                    self.send("PLAY_CARD", {"cardType": card["type"]})
                    return

        if _cost_ok(resources, {WOOD: 1, BRICK: 1, WHEAT: 1, WOOL: 1}):
            vid = pick_settlement_vertex(state, pid)
            if vid is not None and pieces["settlements"] > 0:
                self.send("BUILD_SETTLEMENT", {"vertexId": vid})
                return

        if _cost_ok(resources, {ORE: 2, WHEAT: 3}):
            vid = pick_city_vertex(state, pid)
            if vid is not None and pieces["cities"] > 0:
                self.send("UPGRADE_CITY", {"vertexId": vid})
                return

        eid = pick_affordable_edge(state, pid, resources)
        if eid is not None and pieces["roads"] > 0:
            self.send("BUILD_ROAD", {"edgeId": eid})
            return

        if _cost_ok(resources, {ORE: 1, WHEAT: 1, WOOL: 1}) and state["deckCount"] > 0:
            self.send("BUY_CARD")
            return

        if self._try_bank_trade(state):
            return

        self.send("END_TURN")

    def _try_bank_trade(self, state):
        """4:1 bank trade towards a missing building resource."""
        pid = self.player_id
        you = state["you"]
        resources = you["resources"]
        bank = state["bank"]
        pieces = you["pieces"]

        wanted = []
        if pieces["settlements"] > 0 and pick_settlement_vertex(state, pid) is not None:
            for resource in (WOOD, BRICK, WHEAT, WOOL):
                if resources[resource] < 1:
                    wanted.append(resource)
        if pieces["cities"] > 0 and pick_city_vertex(state, pid) is not None:
            if resources[ORE] < 2:
                wanted.append(ORE)
            if resources[WHEAT] < 3:
                wanted.append(WHEAT)

        for want in wanted:
            if bank[want] < 1:
                continue
            for give in range(5):
                if give != want and resources[give] >= 4:
                    self.send("BANK_TRADE", {"giveType": give, "wantType": want})
                    return True
        return False

    def _card_phase(self, state):
        card = state.get("pendingCard")
        pid = self.player_id
        if card == "knight":
            tile = pick_robber_tile(state, pid)
            victim = robber_victim(state, pid, tile)
            self.send("MOVE_ROBBER", {"tileId": tile, "victimId": victim})
        elif card == "road_building":
            if state.get("freeRoadsLeft", 0) > 0:
                eid = pick_connected_edge(state, pid)
                if eid is not None and state["you"]["pieces"]["roads"] > 0:
                    self.send("BUILD_ROAD", {"edgeId": eid})
                    return
            self.send("END_CARD_EFFECT")
        elif card == "year_of_plenty":
            bank = state.get("bank", [0] * 5)
            vector = [0] * 5
            need = 2
            for resource in range(5):
                take = min(need, bank[resource])
                vector[resource] = take
                need -= take
                if need == 0:
                    break
            self.send("CHOOSE_RESOURCES", {"resources": vector})
        elif card == "monopoly":
            self.send("CHOOSE_RESOURCE", {"resource": self.rng.randrange(5)})
        else:
            self.send("END_CARD_EFFECT")


def run_bots(host, port, names, delay=0.01, verbose=False):
    bots = []
    for index, name in enumerate(names):
        bot = Bot(host, port, name, delay=delay, seed=index, verbose=verbose)
        bot.connect()
        bots.append(bot)
    return bots


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run simple bots against a server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5050)
    parser.add_argument("--count", type=int, default=4)
    parser.add_argument("--delay", type=float, default=0.05)
    args = parser.parse_args()

    bots = run_bots(args.host, args.port, [f"Bot{i + 1}" for i in range(args.count)],
                    delay=args.delay, verbose=True)
    try:
        while not all(bot.finished for bot in bots):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for bot in bots:
            bot.close()
