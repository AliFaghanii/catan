"""Authoritative rules engine for the digital Catan game.

The engine is completely independent of networking and of the GUI, so it can
be unit tested on its own (a hard requirement of the project statement).

Every public method raises :class:`GameError` when the request is illegal and
leaves the state untouched in that case: all validations run before any
mutation.
"""

import random
import time
import uuid

from .algorithms.bfs import UNSET, bfs, reconstruct_path
from .algorithms.dijkstra import INF, dijkstra
from .algorithms.longest_road import longest_road
from .board import build_board
from .constants import (
    ACTION,
    BANK_START,
    CARD_PENDING,
    CITIES_PER_PLAYER,
    COST_CARD,
    COST_CITY,
    COST_SETTLEMENT,
    DEV_CARD_SUPPLY,
    DISCARD,
    FINISHED,
    LARGEST_ARMY_MIN,
    LOBBY,
    LONGEST_ROAD_MIN,
    PAUSED,
    ROBBER,
    SETUP_FORWARD,
    SETUP_REVERSE,
    TRADE_PENDING,
    WAIT_ROLL,
    WIN_POINTS,
    WOOD,
    BRICK,
    RESOURCE_COUNT,
)
from .ds.dynamic_array import DynamicArray
from .ds.stack import Stack
from .models import DevCard, GameError, MatchResult, Player, Trade

PLAYABLE_NON_VP = ("knight", "road_building", "year_of_plenty", "monopoly")


class Game:
    def __init__(self, num_players: int = 4, seed=None):
        if num_players not in (3, 4):
            raise ValueError("Catan needs 3 or 4 players")
        self.num_players = num_players
        self.rng = random.Random(seed)
        self.game_id = uuid.uuid4().hex[:10]
        self.board = None
        self.players = []
        self.phase = LOBBY
        self.turn_order = []
        self.current_index = 0
        self.turn_no = 0
        self.version = 0
        self.bank = [BANK_START] * RESOURCE_COUNT
        self.dev_deck = None
        self.awards = {"longest_road": None, "largest_army": None}
        self.road_lengths = {}
        self.pending_trade = None
        self.pending_card = None
        self.pending_deferred = False
        self.free_roads_left = 0
        self.discard_pending = {}
        self.dice = None
        self.events = DynamicArray()
        self.event_seq = 0
        self.winner = None
        self.start_time = 0.0
        self.end_time = 0.0
        self.trade_count = 0
        self.match_result = None
        self._resume_phase = None
        self.paused_at = None
        self._new_events = []
        self._trade_seq = 0

    # ================================================================== #
    # lobby
    # ================================================================== #
    def add_player(self, name: str) -> Player:
        if self.phase != LOBBY:
            raise GameError("GAME_ALREADY_STARTED", "مسابقه آغاز شده است")
        if len(self.players) >= self.num_players:
            raise GameError("GAME_FULL", "ظرفیت بازیکنان تکمیل است")
        name = (name or "").strip() or f"Player{len(self.players) + 1}"
        if any(p.name == name for p in self.players):
            raise GameError("DUPLICATE_NAME", "این نام قبلاً انتخاب شده است")
        player = Player(len(self.players), name)
        player.token = uuid.uuid4().hex
        self.players.append(player)
        self._emit("JOIN", f"{name} به بازی پیوست", actor=player.id)
        self.version += 1
        return player

    def start(self) -> None:
        if self.phase != LOBBY:
            raise GameError("ALREADY_STARTED", "بازی قبلاً شروع شده است")
        if len(self.players) != self.num_players:
            raise GameError("NOT_ENOUGH_PLAYERS", "تعداد بازیکنان کامل نیست")

        self.board = build_board(self.rng)
        deck = []
        for card_type, count in DEV_CARD_SUPPLY.items():
            deck.extend([card_type] * count)
        self.rng.shuffle(deck)
        self.dev_deck = Stack(len(deck))
        for card_type in deck:
            self.dev_deck.push(card_type)

        order = list(range(self.num_players))
        self.rng.shuffle(order)
        self.turn_order = order
        self.current_index = 0
        self.phase = SETUP_FORWARD
        self.turn_no = 0
        self.start_time = time.time()
        self.road_lengths = {p.id: 0 for p in self.players}
        names = " → ".join(self.players[pid].name for pid in order)
        self._emit("GAME_STARTED", f"بازی آغاز شد. ترتیب نوبت‌ها: {names}")
        self.version += 1

    # ================================================================== #
    # helpers
    # ================================================================== #
    def current_player(self):
        if not self.turn_order or self.phase in (LOBBY, FINISHED):
            if self.phase == FINISHED and self.turn_order:
                return self.turn_order[self.current_index]
            return None
        return self.turn_order[self.current_index]

    def player(self, pid: int) -> Player:
        if pid is None or pid < 0 or pid >= len(self.players):
            raise GameError("UNKNOWN_PLAYER", "شناسهٔ بازیکن نامعتبر است")
        return self.players[pid]

    def _require_phase(self, *phases):
        if self.phase not in phases:
            raise GameError(
                "WRONG_PHASE",
                f"این عملیات در فاز {self.phase} مجاز نیست",
            )

    def _require_turn(self, pid: int):
        if self.current_player() != pid:
            raise GameError("NOT_YOUR_TURN", "نوبت شما نیست")

    def _require_player(self, pid: int) -> Player:
        player = self.player(pid)
        return player

    def _emit(self, etype, message, actor=None, public=True, data=None, recipients=None):
        event = {
            "id": self.event_seq,
            "type": etype,
            "actor": actor,
            "message": message,
            "public": public,
            "data": data or {},
            "recipients": list(recipients) if recipients else None,
        }
        self.event_seq += 1
        self.events.append(event)
        self._new_events.append(event)

    def _pname(self, pid) -> str:
        if pid is None:
            return "—"
        return self.players[pid].name

    # ------------------------------------------------------------------ #
    # resource helpers
    # ------------------------------------------------------------------ #
    def _pay(self, pid: int, cost: dict) -> None:
        player = self.players[pid]
        for resource, amount in cost.items():
            if player.resources[resource] < amount:
                raise GameError("INSUFFICIENT_RESOURCES", "منابع کافی ندارید")
        for resource, amount in cost.items():
            player.resources[resource] -= amount
            # spent resources go back to the bank (project invariant:
            # bank + players == initial supply at all times)
            self.bank[resource] += amount

    def _road_cost(self, edge) -> dict:
        return {WOOD: edge.weight, BRICK: edge.weight}

    def _can_afford(self, pid: int, cost: dict) -> bool:
        return all(self.players[pid].resources[r] >= a for r, a in cost.items())

    # ------------------------------------------------------------------ #
    # building placement helpers
    # ------------------------------------------------------------------ #
    def _vertex_free_for_settlement(self, vid: int) -> bool:
        vertex = self.board.vertices[vid]
        if vertex.building is not None:
            return False
        for neighbour in vertex.neighbors:
            if self.board.vertices[neighbour].building is not None:
                return False
        return True

    def _road_connected(self, pid: int, edge) -> bool:
        board = self.board
        for vid in (edge.a, edge.b):
            vertex = board.vertices[vid]
            if vertex.building is not None and vertex.building["owner"] != pid:
                continue  # cannot use this side of the edge
            if vertex.building is not None and vertex.building["owner"] == pid:
                return True
            for eid in vertex.edges:
                other = board.edges[eid]
                if other.id == edge.id:
                    continue
                if other.owner == pid:
                    return True
        return False

    def _vertex_has_own_road(self, pid: int, vid: int) -> bool:
        for eid in self.board.vertices[vid].edges:
            if self.board.edges[eid].owner == pid:
                return True
        return False

    # ------------------------------------------------------------------ #
    # longest road / awards
    # ------------------------------------------------------------------ #
    def longest_road_for(self, pid: int):
        board = self.board

        def blocked(vid):
            building = board.vertices[vid].building
            return building is not None and building["owner"] != pid

        def incident(vid):
            for eid in board.vertices[vid].edges:
                edge = board.edges[eid]
                if edge.owner == pid:
                    yield eid, (edge.b if edge.a == vid else edge.a)

        starts = []
        for vertex in board.vertices:
            if any(board.edges[eid].owner == pid for eid in vertex.edges):
                starts.append(vertex.id)

        return longest_road(len(board.edges), starts, incident, blocked)

    def recompute_awards(self) -> None:
        lengths = {p.id: self.longest_road_for(p.id)[0] for p in self.players}
        self.road_lengths = lengths

        # --- longest road ------------------------------------------------
        candidates = [pid for pid, length in lengths.items() if length >= LONGEST_ROAD_MIN]
        previous = self.awards["longest_road"]
        if not candidates:
            self.awards["longest_road"] = None
        else:
            best = max(lengths[pid] for pid in candidates)
            top = [pid for pid in candidates if lengths[pid] == best]
            if len(top) == 1:
                self.awards["longest_road"] = top[0]
            else:
                self.awards["longest_road"] = previous if previous in top else None

        # --- largest army ------------------------------------------------
        army_candidates = [p.id for p in self.players if p.knights_played >= LARGEST_ARMY_MIN]
        previous_army = self.awards["largest_army"]
        if not army_candidates:
            self.awards["largest_army"] = None
        else:
            best_knights = max(self.players[pid].knights_played for pid in army_candidates)
            top = [pid for pid in army_candidates
                   if self.players[pid].knights_played == best_knights]
            if len(top) == 1:
                self.awards["largest_army"] = top[0]
            else:
                self.awards["largest_army"] = previous_army if previous_army in top else None

    # ------------------------------------------------------------------ #
    # victory points
    # ------------------------------------------------------------------ #
    def public_vp(self, pid: int) -> int:
        points = 0
        for vertex in self.board.vertices:
            building = vertex.building
            if building and building["owner"] == pid:
                points += 1 if building["type"] == "settlement" else 2
        if self.awards["longest_road"] == pid:
            points += 2
        if self.awards["largest_army"] == pid:
            points += 2
        return points

    def total_vp(self, pid: int) -> int:
        return self.public_vp(pid) + self.players[pid].victory_point_cards()

    def _check_victory(self) -> None:
        pid = self.current_player()
        if pid is None:
            return
        if self.total_vp(pid) >= WIN_POINTS:
            self.phase = FINISHED
            self.winner = pid
            self.end_time = time.time()
            self._emit("VICTORY", f"{self._pname(pid)} با {self.total_vp(pid)} امتیاز برنده شد")
            self.match_result = MatchResult(
                self.game_id,
                self.start_time,
                self.end_time,
                pid,
                [p.id for p in self.players],
                {p.id: self.total_vp(p.id) for p in self.players},
                self.trade_count,
                self.turn_no,
                names={p.id: p.name for p in self.players},
            )

    # ------------------------------------------------------------------ #
    # production
    # ------------------------------------------------------------------ #
    def _distribute(self, number: int):
        demand = [0] * RESOURCE_COUNT
        allocation = []  # (pid, resource, amount)
        board = self.board
        for tile in board.tiles:
            if tile.id == board.robber_tile:
                continue
            if tile.number != number or tile.resource is None:
                continue
            resource = tile.resource
            for vid in tile.vertices:
                building = board.vertices[vid].building
                if building is None:
                    continue
                amount = 1 if building["type"] == "settlement" else 2
                demand[resource] += amount
                allocation.append((building["owner"], resource, amount))

        blocked = []
        gained = {}
        for resource in range(RESOURCE_COUNT):
            if demand[resource] == 0:
                continue
            if self.bank[resource] < demand[resource]:
                blocked.append(resource)
                continue
            self.bank[resource] -= demand[resource]
            for pid, res, amount in allocation:
                if res != resource:
                    continue
                self.players[pid].resources[resource] += amount
                gained.setdefault(pid, {})[resource] = gained.setdefault(pid, {}).get(resource, 0) + amount
        return gained, blocked

    # ================================================================== #
    # setup phase
    # ================================================================== #
    def place_initial(self, pid: int, vertex_id: int, edge_id: int) -> None:
        self._require_phase(SETUP_FORWARD, SETUP_REVERSE)
        self._require_turn(pid)
        board = self.board
        if not (0 <= vertex_id < len(board.vertices)):
            raise GameError("INVALID_VERTEX", "شناسهٔ تقاطع نامعتبر است")
        if not (0 <= edge_id < len(board.edges)):
            raise GameError("INVALID_EDGE", "شناسهٔ یال نامعتبر است")
        if not self._vertex_free_for_settlement(vertex_id):
            raise GameError("VERTEX_OCCUPIED", "این تقاطع یا همسایهٔ آن اشغال شده است")
        edge = board.edges[edge_id]
        if edge.owner is not None:
            raise GameError("EDGE_OCCUPIED", "این یال قبلاً ساخته شده است")
        if vertex_id not in (edge.a, edge.b):
            raise GameError("EDGE_NOT_ADJACENT", "یال انتخابی به تقاطع متصل نیست")

        player = self.players[pid]
        if player.settlements_left <= 0:
            raise GameError("NO_PIECES", "قطعهٔ شهرک تمام شده است")
        if player.roads_left <= 0:
            raise GameError("NO_PIECES", "قطعهٔ جاده تمام شده است")

        board.vertices[vertex_id].building = {"type": "settlement", "owner": pid}
        player.settlements_left -= 1
        edge.owner = pid
        player.roads_left -= 1

        self._emit("PLACE_INITIAL",
                   f"{player.name} شهرک و جادهٔ اولیه را ساخت",
                   actor=pid,
                   data={"vertex": vertex_id, "edge": edge_id})

        if self.phase == SETUP_REVERSE:
            # aggregate the demand per resource first; per section 3.3 a
            # resource whose total demand exceeds the bank is not paid to
            # anybody at all.
            demand = [0] * RESOURCE_COUNT
            for tile_id in board.vertices[vertex_id].tiles:
                tile = board.tiles[tile_id]
                if tile.resource is not None:
                    demand[tile.resource] += 1
            gained = {}
            for resource in range(RESOURCE_COUNT):
                amount = demand[resource]
                if amount == 0 or self.bank[resource] < amount:
                    continue
                self.bank[resource] -= amount
                player.resources[resource] += amount
                gained[resource] = amount
            if gained:
                self._emit("SETUP_RESOURCES",
                           f"{player.name} منابع اولیهٔ خود را دریافت کرد",
                           actor=pid,
                           public=False,
                           data={"resources": gained},
                           recipients=[pid])

        self._advance_setup()
        self.version += 1

    def _advance_setup(self) -> None:
        n = self.num_players
        if self.phase == SETUP_FORWARD:
            if self.current_index + 1 < n:
                self.current_index += 1
            else:
                self.phase = SETUP_REVERSE
                self._emit("SETUP_REVERSE", "دور دوم استقرار آغاز شد (ترتیب معکوس)")
        else:  # SETUP_REVERSE
            if self.current_index - 1 >= 0:
                self.current_index -= 1
            else:
                self.turn_no = 1
                self.current_index = 0
                self.recompute_awards()
                self._begin_turn()
                self._emit("SETUP_DONE", "استقرار اولیه کامل شد؛ نوبت‌های عادی آغاز شد")

    def _begin_turn(self) -> None:
        pid = self.current_player()
        if pid is None:
            return
        self.players[pid].cards_played_this_turn = 0
        self.dice = None
        if self.players[pid].deferred_yop and sum(self.bank) >= 2:
            self.phase = CARD_PENDING
            self.pending_card = "year_of_plenty"
            self.pending_deferred = True
            self._emit("CARD_PENDING",
                       f"کارت فراوانی سال {self._pname(pid)} به این نوبت موکول شده بود",
                       actor=pid)
            return
        self.phase = WAIT_ROLL

    # ================================================================== #
    # dice
    # ================================================================== #
    def roll_dice(self, pid: int) -> dict:
        self._require_phase(WAIT_ROLL)
        self._require_turn(pid)
        d1 = self.rng.randint(1, 6)
        d2 = self.rng.randint(1, 6)
        total = d1 + d2
        self.dice = {"d1": d1, "d2": d2, "total": total}

        if total == 7:
            self._emit("DICE", f"{self._pname(pid)} تاس انداخت: {d1}+{d2}=7 (راھزن)",
                       actor=pid, data=dict(self.dice))
            self.discard_pending = {}
            for player in self.players:
                if player.resource_total() > 7:
                    self.discard_pending[player.id] = player.resource_total() // 2
            if self.discard_pending:
                self.phase = DISCARD
                self._emit("DISCARD_REQUIRED",
                           "بازیکنان دارای بیش از هفت کارت باید دورریزی کنند",
                           data={"pending": dict(self.discard_pending)})
            else:
                self.phase = ROBBER
                self._emit("ROBBER_PHASE", "راھزن باید جابه‌جا شود", actor=pid)
        else:
            gained, blocked = self._distribute(total)
            self.phase = ACTION
            self._emit("DICE", f"{self._pname(pid)} تاس انداخت: {d1}+{d2}={total}",
                       actor=pid, data=dict(self.dice))
            if gained:
                for owner, resources in gained.items():
                    self._emit("PRODUCTION",
                               f"{self._pname(owner)} منابع تولید کرد",
                               actor=owner,
                               public=(owner == pid),
                               data={"resources": resources},
                               recipients=None if owner == pid else [owner])
            if blocked:
                self._emit("BANK_SHORTAGE",
                           "موجودی بانک برای برخی منابع کافی نبود؛ آن منابع توزیع نشد",
                           data={"resources": blocked})
        self.version += 1
        return dict(self.dice)

    # ================================================================== #
    # discard / robber
    # ================================================================== #
    def discard(self, pid: int, resources) -> None:
        self._require_phase(DISCARD)
        if pid not in self.discard_pending:
            raise GameError("NOT_DISCARDING", "شما مشمول دورریزی نیستید")
        required = self.discard_pending[pid]
        vector = self._validate_vector(resources, "resources")
        if sum(vector) != required:
            raise GameError("INVALID_DISCARD", f"باید دقیقاً {required} کارت دور بریزید")
        player = self.players[pid]
        for resource in range(RESOURCE_COUNT):
            if vector[resource] > player.resources[resource]:
                raise GameError("INVALID_DISCARD", "تعداد کارت‌های انتخابی بیش از موجودی است")
        for resource in range(RESOURCE_COUNT):
            player.resources[resource] -= vector[resource]
            self.bank[resource] += vector[resource]
        del self.discard_pending[pid]
        self._emit("DISCARD", f"{player.name} {required} کارت دور ریخت", actor=pid)
        if not self.discard_pending:
            self.phase = ROBBER
            self._emit("ROBBER_PHASE", "راھزن باید جابه‌جا شود", actor=self.current_player())
        self.version += 1

    def move_robber(self, pid: int, tile_id: int, victim_id=None) -> None:
        is_knight = self.phase == CARD_PENDING and self.pending_card == "knight"
        if not is_knight:
            self._require_phase(ROBBER)
        self._require_turn(pid)
        board = self.board
        if not (0 <= tile_id < len(board.tiles)):
            raise GameError("INVALID_TILE", "شناسهٔ زمین نامعتبر است")
        if tile_id == board.robber_tile:
            raise GameError("ROBBER_SAME_TILE", "راھزن باید به زمین دیگری منتقل شود")

        tile = board.tiles[tile_id]

        # validate the victim *before* touching the state.  When no victim id
        # was sent the move is only legal if nobody on the tile is eligible,
        # otherwise the current player has to choose one of them.
        def eligible(victim_player) -> bool:
            return (
                victim_player.id != pid
                and victim_player.resource_total() > 0
                and any(board.vertices[vid].building is not None
                        and board.vertices[vid].building["owner"] == victim_player.id
                        for vid in tile.vertices)
            )

        victim = None
        if victim_id is not None:
            try:
                victim = self.player(int(victim_id))
            except (TypeError, ValueError, GameError):
                raise GameError("INVALID_VICTIM", "شناسهٔ قربانی نامعتبر است")
            if victim.id == pid:
                raise GameError("INVALID_VICTIM", "نمی‌توانید از خودتان بدزدید")
            if not eligible(victim):
                raise GameError("INVALID_VICTIM", "این بازیکن روی زمین انتخابی سازهٔ واجد شرایط ندارد")
        else:
            for candidate in self.players:
                if eligible(candidate):
                    raise GameError("VICTIM_REQUIRED",
                                    "باید یکی از حریفان واجد شرایط روی این زمین را انتخاب کنید")

        board.robber_tile = tile_id
        self._emit("MOVE_ROBBER",
                   f"{self._pname(pid)} راھزن را به زمین {tile_id} منتقل کرد",
                   actor=pid, data={"tile": tile_id})

        if victim is not None:
            pool = []
            for resource in range(RESOURCE_COUNT):
                pool.extend([resource] * victim.resources[resource])
            stolen = self.rng.choice(pool)
            victim.resources[stolen] -= 1
            self.players[pid].resources[stolen] += 1
            self._emit("STEAL",
                       f"{self._pname(pid)} یک کارت از {victim.name} دزدید",
                       actor=pid,
                       public=True,
                       data={"victim": victim_id},
                       recipients=None)
            self._emit("STEAL_DETAIL",
                       f"کارت دزدیده‌شده: {stolen}",
                       actor=pid, public=False,
                       data={"resource": stolen},
                       recipients=[pid, victim_id])

        if is_knight:
            self.pending_card = None
            self.pending_deferred = False
            self.recompute_awards()
            self.phase = ACTION
            self._emit("CARD_RESOLVED", "اثر کارت شوالیه کامل شد", actor=pid)
            self._check_victory()
        else:
            self.phase = ACTION
        self.version += 1

    # ================================================================== #
    # building
    # ================================================================== #
    def build_road(self, pid: int, edge_id: int) -> None:
        free = False
        if self.phase == CARD_PENDING and self.pending_card == "road_building":
            if self.free_roads_left <= 0:
                raise GameError("CARD_EXHAUSTED", "سهمیهٔ جادهٔ رایگان تمام شده است")
            free = True
        else:
            self._require_phase(ACTION)
        self._require_turn(pid)

        board = self.board
        if not (0 <= edge_id < len(board.edges)):
            raise GameError("INVALID_EDGE", "شناسهٔ یال نامعتبر است")
        edge = board.edges[edge_id]
        if edge.owner is not None:
            raise GameError("EDGE_OCCUPIED", "این یال قبلاً ساخته شده است")
        player = self.players[pid]
        if player.roads_left <= 0:
            raise GameError("NO_PIECES", "قطعهٔ جاده تمام شده است")
        if not self._road_connected(pid, edge):
            raise GameError("NOT_CONNECTED", "جاده باید به شبکهٔ شما متصل باشد")
        if not free:
            self._pay(pid, self._road_cost(edge))

        edge.owner = pid
        player.roads_left -= 1
        self._emit("BUILD_ROAD",
                   f"{player.name} یک جاده ساخت" + (" (رایگان)" if free else ""),
                   actor=pid, data={"edge": edge_id, "free": free})

        self.recompute_awards()
        if free:
            self.free_roads_left -= 1
            if self.free_roads_left <= 0:
                self.pending_card = None
                self.pending_deferred = False
                self.phase = ACTION
                self._emit("CARD_RESOLVED", "اثر کارت ساخت جاده کامل شد", actor=pid)
        self._check_victory()
        self.version += 1

    def build_settlement(self, pid: int, vertex_id: int) -> None:
        self._require_phase(ACTION)
        self._require_turn(pid)
        board = self.board
        if not (0 <= vertex_id < len(board.vertices)):
            raise GameError("INVALID_VERTEX", "شناسهٔ تقاطع نامعتبر است")
        if not self._vertex_free_for_settlement(vertex_id):
            raise GameError("VERTEX_OCCUPIED", "این تقاطع یا همسایهٔ آن اشغال شده است")
        player = self.players[pid]
        if player.settlements_left <= 0:
            raise GameError("NO_PIECES", "قطعهٔ شهرک تمام شده است")
        if not self._vertex_has_own_road(pid, vertex_id):
            raise GameError("NOT_CONNECTED", "شهرک باید به جادهٔ شما متصل باشد")
        self._pay(pid, COST_SETTLEMENT)

        board.vertices[vertex_id].building = {"type": "settlement", "owner": pid}
        player.settlements_left -= 1
        self._emit("BUILD_SETTLEMENT", f"{player.name} یک شهرک ساخت",
                   actor=pid, data={"vertex": vertex_id})
        self.recompute_awards()
        self._check_victory()
        self.version += 1

    def upgrade_city(self, pid: int, vertex_id: int) -> None:
        self._require_phase(ACTION)
        self._require_turn(pid)
        board = self.board
        if not (0 <= vertex_id < len(board.vertices)):
            raise GameError("INVALID_VERTEX", "شناسهٔ تقاطع نامعتبر است")
        building = board.vertices[vertex_id].building
        if building is None or building["owner"] != pid:
            raise GameError("NOT_YOUR_SETTLEMENT", "شهرک شما در این تقاطع نیست")
        if building["type"] != "settlement":
            raise GameError("ALREADY_CITY", "این تقاطع قبلاً شهر است")
        player = self.players[pid]
        if player.cities_left <= 0:
            raise GameError("NO_PIECES", "قطعهٔ شهر تمام شده است")
        self._pay(pid, COST_CITY)

        board.vertices[vertex_id].building = {"type": "city", "owner": pid}
        player.cities_left -= 1
        player.settlements_left += 1  # the settlement piece returns
        self._emit("UPGRADE_CITY", f"{player.name} یک شهرک را به شهر ارتقا داد",
                   actor=pid, data={"vertex": vertex_id})
        self._check_victory()
        self.version += 1

    # ================================================================== #
    # development cards
    # ================================================================== #
    def buy_card(self, pid: int) -> str:
        self._require_phase(ACTION)
        self._require_turn(pid)
        if self.dev_deck.is_empty():
            raise GameError("DECK_EMPTY", "دستهٔ کارت توسعه خالی است")
        self._pay(pid, COST_CARD)
        card_type = self.dev_deck.pop()
        self.players[pid].dev_cards.append(DevCard(card_type, self.turn_no))
        self._emit("BUY_CARD", f"{self._pname(pid)} یک کارت توسعه خرید",
                   actor=pid, public=True)
        self._emit("BUY_CARD_DETAIL", f"کارت خریداری‌شده: {card_type}",
                   actor=pid, public=False,
                   data={"card": card_type},
                   recipients=[pid])
        self._check_victory()  # a hidden victory point card may be the 10th point
        self.version += 1
        return card_type

    def play_card(self, pid: int, card_type: str, params: dict = None) -> None:
        params = params or {}
        self._require_phase(ACTION)
        self._require_turn(pid)
        player = self.players[pid]

        if card_type == "victory_point":
            raise GameError("CARD_NOT_PLAYABLE", "کارت امتیاز پیروزی بازی نمی‌شود")

        card = None
        for candidate in player.dev_cards:
            if candidate.type == card_type and candidate.turn_bought < self.turn_no:
                card = candidate
                break
        if card is None:
            raise GameError("CARD_NOT_AVAILABLE", "این کارت را در دست ندارید یا تازه خریده‌اید")
        if player.cards_played_this_turn > 0:
            raise GameError("CARD_LIMIT", "در هر نوبت فقط یک کارت غیرامتیازی می‌توان بازی کرد")

        player.cards_played_this_turn += 1
        player.dev_cards.remove(card)

        if card_type == "knight":
            player.knights_played += 1
            self.pending_card = "knight"
            self.pending_deferred = False
            self.phase = CARD_PENDING
            self._emit("PLAY_CARD", f"{player.name} کارت شوالیه بازی کرد",
                       actor=pid, data={"card": card_type})
            self.recompute_awards()

        elif card_type == "road_building":
            self.pending_card = "road_building"
            self.pending_deferred = False
            self.free_roads_left = 2
            self.phase = CARD_PENDING
            self._emit("PLAY_CARD", f"{player.name} کارت ساخت جاده بازی کرد",
                       actor=pid, data={"card": card_type})

        elif card_type == "year_of_plenty":
            if sum(self.bank) < 2:
                player.deferred_yop = True
                self._emit("PLAY_CARD",
                           "بانک کمتر از دو کارت دارد؛ اثر کارت فراوانی سال به نوبت بعد موکول شد",
                           actor=pid, data={"card": card_type, "deferred": True})
            else:
                self.pending_card = "year_of_plenty"
                self.pending_deferred = False
                self.phase = CARD_PENDING
                self._emit("PLAY_CARD", f"{player.name} کارت فراوانی سال بازی کرد",
                           actor=pid, data={"card": card_type})

        elif card_type == "monopoly":
            self.pending_card = "monopoly"
            self.pending_deferred = False
            self.phase = CARD_PENDING
            self._emit("PLAY_CARD", f"{player.name} کارت انحصار بازی کرد",
                       actor=pid, data={"card": card_type})

        else:
            raise GameError("UNKNOWN_CARD", "نوع کارت ناشناخته است")

        self.version += 1

    def choose_resources(self, pid: int, resources) -> None:
        self._require_phase(CARD_PENDING)
        if self.pending_card != "year_of_plenty":
            raise GameError("WRONG_PHASE", "در حال حاضر انتخاب منبع لازم نیست")
        self._require_turn(pid)
        vector = self._validate_vector(resources, "resources")
        if sum(vector) != 2:
            raise GameError("INVALID_SELECTION", "دقیقاً دو واحد منبع انتخاب کنید")
        for resource in range(RESOURCE_COUNT):
            if self.bank[resource] < vector[resource]:
                raise GameError("BANK_EMPTY", "بانک این منبع را ندارد")
        player = self.players[pid]
        for resource in range(RESOURCE_COUNT):
            player.resources[resource] += vector[resource]
            self.bank[resource] -= vector[resource]
        self._emit("CARD_RESOLVED", f"{player.name} دو واحد منبع از کارت فراوانی سال گرفت",
                   actor=pid, public=False, data={"resources": vector},
                   recipients=[pid])
        deferred = self.pending_deferred
        self.pending_card = None
        self.pending_deferred = False
        player.deferred_yop = False
        self.phase = WAIT_ROLL if deferred else ACTION
        self.version += 1

    def choose_resource(self, pid: int, resource) -> None:
        self._require_phase(CARD_PENDING)
        if self.pending_card != "monopoly":
            raise GameError("WRONG_PHASE", "در حال حاضر انتخاب منبع لازم نیست")
        self._require_turn(pid)
        if (not isinstance(resource, int) or isinstance(resource, bool)
                or not (0 <= resource < RESOURCE_COUNT)):
            raise GameError("INVALID_SELECTION", "نوع منبع نامعتبر است")
        total = 0
        for player in self.players:
            if player.id == pid:
                continue
            amount = player.resources[resource]
            if amount:
                player.resources[resource] = 0
                self.players[pid].resources[resource] += amount
                total += amount
        self._emit("CARD_RESOLVED",
                   f"{self._pname(pid)} با انحصار {total} واحد از یک منبع را گرفت",
                   actor=pid, data={"resource": resource, "amount": total})
        self.pending_card = None
        self.pending_deferred = False
        self.phase = ACTION
        self.version += 1

    def end_card_effect(self, pid: int) -> None:
        self._require_phase(CARD_PENDING)
        if self.pending_card != "road_building":
            raise GameError("WRONG_PHASE", "این کارت خودکار کامل می‌شود")
        self._require_turn(pid)
        self.pending_card = None
        self.pending_deferred = False
        self.free_roads_left = 0
        self.phase = ACTION
        self._emit("CARD_RESOLVED", "اثر کارت ساخت جاده پایان یافت", actor=pid)
        self.version += 1

    # ================================================================== #
    # trading
    # ================================================================== #
    def _validate_vector(self, vector, field="vector") -> list:
        if not isinstance(vector, (list, tuple)) or len(vector) != RESOURCE_COUNT:
            raise GameError("INVALID_PAYLOAD", f"{field} باید بردار پنج‌عضوی باشد")
        out = []
        for value in vector:
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise GameError("INVALID_PAYLOAD", f"{field} باید اعداد صحیح نامنفی باشد")
            out.append(value)
        return out

    def propose_trade(self, pid: int, receiver: int, give, want) -> int:
        self._require_phase(ACTION)
        self._require_turn(pid)
        if self.pending_trade is not None:
            raise GameError("TRADE_OPEN", "یک پیشنهاد معامله باز است")
        if receiver == pid or not (0 <= receiver < len(self.players)):
            raise GameError("INVALID_RECEIVER", "گیرندهٔ معامله نامعتبر است")
        give_vector = self._validate_vector(give, "give")
        want_vector = self._validate_vector(want, "want")
        if sum(give_vector) <= 0 or sum(want_vector) <= 0:
            raise GameError("INVALID_TRADE", "مجموع هر طرف معامله باید مثبت باشد")
        proposer = self.players[pid]
        for resource in range(RESOURCE_COUNT):
            if proposer.resources[resource] < give_vector[resource]:
                raise GameError("INSUFFICIENT_RESOURCES", "منابع پیشنهادی کافی ندارید")

        self._trade_seq += 1
        trade = Trade(f"t{self._trade_seq}", pid, receiver, give_vector, want_vector, self.turn_no)
        self.pending_trade = trade
        self.phase = TRADE_PENDING
        self._emit("PROPOSE_TRADE",
                   f"{self._pname(pid)} به {self._pname(receiver)} پیشنهاد معامله داد",
                   actor=pid,
                   data={"tradeId": trade.id, "give": give_vector, "want": want_vector,
                         "receiver": receiver})
        self.version += 1
        return self._trade_seq

    def _require_trade(self, pid: int, trade_id) -> Trade:
        self._require_phase(TRADE_PENDING)
        trade = self.pending_trade
        if trade is None or (trade_id is not None and str(trade_id) != str(trade.id)):
            raise GameError("TRADE_NOT_FOUND", "پیشنهاد معامله یافت نشد")
        return trade

    def accept_trade(self, pid: int, trade_id) -> None:
        trade = self._require_trade(pid, trade_id)
        if pid != trade.receiver:
            raise GameError("NOT_TRADE_RECEIVER", "شما گیرندهٔ این پیشنهاد نیستید")
        proposer = self.players[trade.proposer]
        receiver = self.players[trade.receiver]
        for resource in range(RESOURCE_COUNT):
            if proposer.resources[resource] < trade.give[resource]:
                raise GameError("INSUFFICIENT_RESOURCES", "پیشنهاددهنده منابع کافی ندارد")
            if receiver.resources[resource] < trade.want[resource]:
                raise GameError("INSUFFICIENT_RESOURCES", "شما منابع کافی ندارید")
        for resource in range(RESOURCE_COUNT):
            proposer.resources[resource] -= trade.give[resource]
            receiver.resources[resource] += trade.give[resource]
            receiver.resources[resource] -= trade.want[resource]
            proposer.resources[resource] += trade.want[resource]
        self.pending_trade = None
        self.trade_count += 1
        self.phase = ACTION
        self._emit("TRADE_ACCEPTED",
                   f"{receiver.name} پیشنهاد {proposer.name} را پذیرفت",
                   actor=pid)
        self.version += 1

    def reject_trade(self, pid: int, trade_id) -> None:
        trade = self._require_trade(pid, trade_id)
        if pid != trade.receiver:
            raise GameError("NOT_TRADE_RECEIVER", "شما گیرندهٔ این پیشنهاد نیستید")
        self.pending_trade = None
        self.phase = ACTION
        self._emit("TRADE_REJECTED", f"{self._pname(pid)} پیشنهاد معامله را رد کرد", actor=pid)
        self.version += 1

    def cancel_trade(self, pid: int, trade_id) -> None:
        trade = self._require_trade(pid, trade_id)
        if pid != trade.proposer:
            raise GameError("NOT_TRADE_PROPOSER", "فقط پیشنهاددهنده می‌تواند لغو کند")
        self.pending_trade = None
        self.phase = ACTION
        self._emit("TRADE_CANCELLED", f"{self._pname(pid)} پیشنهاد معامله را لغو کرد", actor=pid)
        self.version += 1

    def bank_trade(self, pid: int, give_resource: int, want_resource: int) -> None:
        self._require_phase(ACTION)
        self._require_turn(pid)
        if not (0 <= give_resource < RESOURCE_COUNT) or not (0 <= want_resource < RESOURCE_COUNT):
            raise GameError("INVALID_SELECTION", "نوع منبع نامعتبر است")
        if give_resource == want_resource:
            raise GameError("INVALID_TRADE", "نوع پرداختی و دریافتی باید متفاوت باشد")
        player = self.players[pid]
        if player.resources[give_resource] < 4:
            raise GameError("INSUFFICIENT_RESOURCES", "برای معامله با بانک چهار واحد لازم است")
        if self.bank[want_resource] < 1:
            raise GameError("BANK_EMPTY", "بانک این منبع را ندارد")
        player.resources[give_resource] -= 4
        self.bank[give_resource] += 4
        self.bank[want_resource] -= 1
        player.resources[want_resource] += 1
        self.trade_count += 1
        self._emit("BANK_TRADE", f"{player.name} با بانک معامله کرد", actor=pid,
                   data={"give": give_resource, "want": want_resource})
        self.version += 1

    # ================================================================== #
    # turn flow
    # ================================================================== #
    def end_turn(self, pid: int) -> None:
        self._require_phase(ACTION)
        self._require_turn(pid)
        if self.pending_trade is not None or self.pending_card is not None:
            raise GameError("PENDING_ACTION", "یک عملیات در انتظار پاسخ است")
        self.current_index = (self.current_index + 1) % self.num_players
        self.turn_no += 1
        self._emit("TURN_END", f"نوبت {self._pname(pid)} پایان یافت", actor=pid)
        self._begin_turn()
        self._emit("TURN_START", f"نوبت {self._pname(self.current_player())} آغاز شد",
                   actor=self.current_player())
        self._check_victory()
        self.version += 1

    # ================================================================== #
    # route advisor
    # ================================================================== #
    def _route_blocked(self, pid: int, vid: int) -> bool:
        building = self.board.vertices[vid].building
        return building is not None and building["owner"] != pid

    def suggest_route(self, pid: int, target_vertex: int) -> dict:
        self._require_phase(ACTION)
        board = self.board
        if not (0 <= target_vertex < len(board.vertices)):
            raise GameError("INVALID_VERTEX", "شناسهٔ تقاطع نامعتبر است")

        sources = []
        for vertex in board.vertices:
            if self._route_blocked(pid, vertex.id):
                continue
            building = vertex.building
            if building is not None and building["owner"] == pid:
                sources.append(vertex.id)
                continue
            if any(board.edges[eid].owner == pid for eid in vertex.edges):
                sources.append(vertex.id)

        def neighbors(u):
            out = []
            for eid in board.vertices[u].edges:
                edge = board.edges[eid]
                if edge.owner is not None:
                    continue
                other = edge.b if edge.a == u else edge.a
                if self._route_blocked(pid, other):
                    continue
                out.append(other)
            return out

        def weighted_neighbors(u):
            out = []
            for eid in board.vertices[u].edges:
                edge = board.edges[eid]
                if edge.owner is not None:
                    continue
                other = edge.b if edge.a == u else edge.a
                if self._route_blocked(pid, other):
                    continue
                out.append((other, edge.weight))
            return out

        blocked_target = self._route_blocked(pid, target_vertex)
        n = len(board.vertices)

        def package(kind, dist, parent, is_weight):
            if blocked_target or dist[target_vertex] in (UNSET, INF):
                return {"algorithm": kind, "reachable": False, "newRoads": None,
                        "vertices": [], "edges": [], "totalWeight": None,
                        "wood": None, "brick": None}
            path = reconstruct_path(parent, target_vertex)
            edges = []
            total_weight = 0
            for i in range(len(path) - 1):
                eid = board.vertex_between(path[i], path[i + 1])
                if eid is None:
                    return {"algorithm": kind, "reachable": False, "newRoads": None,
                            "vertices": [], "edges": [], "totalWeight": None,
                            "wood": None, "brick": None}
                edges.append(eid)
                total_weight += board.edges[eid].weight
            return {
                "algorithm": kind,
                "reachable": True,
                "newRoads": len(edges),
                "vertices": path,
                "edges": edges,
                "totalWeight": total_weight,
                "wood": total_weight,
                "brick": total_weight,
            }

        bfs_dist, bfs_parent = bfs(n, sources, neighbors)
        dij_dist, dij_parent = dijkstra(n, sources, weighted_neighbors)
        return {
            "target": target_vertex,
            "sources": sources,
            "bfs": package("bfs", bfs_dist, bfs_parent, False),
            "dijkstra": package("dijkstra", dij_dist, dij_parent, True),
        }

    def longest_road_info(self, pid: int) -> dict:
        if not isinstance(pid, int) or isinstance(pid, bool) or not (0 <= pid < len(self.players)):
            raise GameError("UNKNOWN_PLAYER", "شناسهٔ بازیکن نامعتبر است")
        length, path = self.longest_road_for(pid)
        return {
            "playerId": pid,
            "length": length,
            "edges": path,
            "holder": self.awards["longest_road"],
        }

    # ================================================================== #
    # connection handling
    # ================================================================== #
    def pause(self) -> None:
        if self.phase == PAUSED:
            # another player dropped while already paused: restart the clock
            # so everybody gets the full grace period to come back
            self.paused_at = time.time()
            return
        if self.phase not in (LOBBY, FINISHED):
            self._resume_phase = self.phase
            self.phase = PAUSED
            self.paused_at = time.time()
            self._emit("PAUSED", "بازی به دلیل قطع اتصال موقتاً متوقف شد")
            self.version += 1

    def resume(self) -> None:
        if self.phase == PAUSED:
            self.phase = self._resume_phase or WAIT_ROLL
            self.paused_at = None
            self._emit("RESUMED", "بازی از سر گرفته شد")
            self.version += 1

    def abort(self) -> None:
        """End the match without a winner; it is *not* stored in the ranking.

        Used when a paused (disconnected) match cannot be continued.
        """
        if self.phase == FINISHED:
            return
        self.phase = FINISHED
        self.winner = None
        self.match_result = None
        self.end_time = time.time()
        self.paused_at = None
        self._emit("ABORTED", "مسابقه بدون ثبت نتیجه خاتمه یافت")
        self.version += 1

    # ================================================================== #
    # state serialisation
    # ================================================================== #
    def state_for(self, pid: int) -> dict:
        current = self.current_player()
        state = {
            "gameId": self.game_id,
            "version": self.version,
            "phase": self.phase,
            "numPlayers": self.num_players,
            "turnNo": self.turn_no,
            "currentPlayer": current,
            "dice": self.dice,
            "awards": dict(self.awards),
            "bank": list(self.bank),
            "deckCount": self.dev_deck.size() if self.dev_deck else 0,
            "pendingCard": self.pending_card,
            "freeRoadsLeft": self.free_roads_left,
            "discardPending": dict(self.discard_pending),
            "pendingTrade": self.pending_trade.to_dict() if self.pending_trade else None,
            "turnOrder": list(self.turn_order),
            "winner": self.winner,
            "players": [],
        }
        if self.board is not None:
            state["board"] = self.board.to_dict()
            state["players"] = [self._public_player(p, current) for p in self.players]
            state["you"] = self._private_player(pid)
        else:
            state["board"] = None
            state["players"] = [self._lobby_player(p) for p in self.players]
            state["you"] = self._lobby_player(self.players[pid]) if 0 <= pid < len(self.players) else None
        return state

    def _lobby_player(self, player: Player) -> dict:
        return {"id": player.id, "name": player.name, "color": player.color,
                "connected": player.connected}

    def _public_player(self, player: Player, current) -> dict:
        data = player.to_public_dict()
        data["publicVp"] = self.public_vp(player.id)
        data["isCurrent"] = player.id == current
        data["isLongestRoad"] = self.awards["longest_road"] == player.id
        data["isLargestArmy"] = self.awards["largest_army"] == player.id
        data["roadLength"] = self.road_lengths.get(player.id, 0)
        return data

    def _private_player(self, pid: int) -> dict:
        if not (0 <= pid < len(self.players)):
            return None
        player = self.players[pid]
        data = player.to_private_dict()
        data["vpPublic"] = self.public_vp(pid)
        data["vpTotal"] = self.total_vp(pid)
        data["roadLength"] = self.road_lengths.get(pid, 0)
        return data

    # ================================================================== #
    # dispatcher
    # ================================================================== #
    def handle(self, pid: int, msg_type: str, payload: dict = None):
        payload = payload or {}
        snapshot = self.events.size()
        seq_snapshot = self.event_seq
        self._new_events = []
        try:
            data = self._dispatch(pid, msg_type, payload)
            return True, {"events": list(self._new_events), "data": data,
                          "version": self.version}
        except GameError as error:
            while self.events.size() > snapshot:
                self.events.pop()
            self.event_seq = seq_snapshot
            self._new_events = []
            return False, {"error": {"code": error.code, "message": error.message},
                           "version": self.version}
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            while self.events.size() > snapshot:
                self.events.pop()
            self.event_seq = seq_snapshot
            self._new_events = []
            return False, {
                "error": {"code": "INVALID_PAYLOAD",
                          "message": f"ساختار پیام نامعتبر است ({error})"},
                "version": self.version,
            }

    def _dispatch(self, pid: int, msg_type: str, payload: dict):
        if msg_type == "GET_STATE":
            return self.state_for(pid)
        if msg_type == "PLACE_INITIAL":
            self.place_initial(pid, int(payload["vertexId"]), int(payload["edgeId"]))
            return None
        if msg_type == "ROLL_DICE":
            return self.roll_dice(pid)
        if msg_type == "END_TURN":
            self.end_turn(pid)
            return None
        if msg_type == "DISCARD":
            self.discard(pid, payload.get("resources"))
            return None
        if msg_type == "MOVE_ROBBER":
            self.move_robber(pid, int(payload["tileId"]), payload.get("victimId"))
            return None
        if msg_type == "BUILD_ROAD":
            self.build_road(pid, int(payload["edgeId"]))
            return None
        if msg_type == "BUILD_SETTLEMENT":
            self.build_settlement(pid, int(payload["vertexId"]))
            return None
        if msg_type == "UPGRADE_CITY":
            self.upgrade_city(pid, int(payload["vertexId"]))
            return None
        if msg_type == "BUY_CARD":
            return {"card": self.buy_card(pid)}
        if msg_type == "PLAY_CARD":
            self.play_card(pid, str(payload.get("cardType", "")), payload)
            return None
        if msg_type == "CHOOSE_RESOURCES":
            self.choose_resources(pid, payload.get("resources"))
            return None
        if msg_type == "CHOOSE_RESOURCE":
            self.choose_resource(pid, payload.get("resource"))
            return None
        if msg_type == "END_CARD_EFFECT":
            self.end_card_effect(pid)
            return None
        if msg_type == "PROPOSE_TRADE":
            trade_id = self.propose_trade(
                pid, int(payload["receiverId"]), payload.get("give"), payload.get("want"))
            return {"tradeId": f"t{trade_id}"}
        if msg_type == "ACCEPT_TRADE":
            self.accept_trade(pid, payload.get("tradeId"))
            return None
        if msg_type == "REJECT_TRADE":
            self.reject_trade(pid, payload.get("tradeId"))
            return None
        if msg_type == "CANCEL_TRADE":
            self.cancel_trade(pid, payload.get("tradeId"))
            return None
        if msg_type == "BANK_TRADE":
            self.bank_trade(pid, int(payload["giveType"]), int(payload["wantType"]))
            return None
        if msg_type == "SUGGEST_ROUTE":
            return self.suggest_route(pid, int(payload["vertexId"]))
        if msg_type == "LONGEST_ROAD":
            target = payload.get("playerId", pid)
            return self.longest_road_info(int(target))
        raise GameError("UNKNOWN_MESSAGE", f"نوع پیام ناشناخته: {msg_type}")
