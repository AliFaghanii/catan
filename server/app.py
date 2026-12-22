"""Central authoritative TCP server.

Threading model
---------------
* one accept thread,
* one reader thread per client (only decodes frames and enqueues them),
* one single processing thread that dequeues requests and mutates the game.

Because every state change happens on the processing thread, two simultaneous
"build on the same edge" requests can never interleave: the queue serialises
them and the rules engine rejects the second one atomically.
"""

import socket
import threading
import time
import traceback

from core.constants import FINISHED, LOBBY, PAUSED
from core.ds.circular_queue import CircularQueue
from core.ds.hash_table import HashTable
from core.game import Game

from .protocol import LineReader, encode
from .store import DataStore

# Requests that may change the game state.  They carry a unique requestId per
# session; a repeated id never executes twice (idempotency cache).
MUTATING_MESSAGES = frozenset({
    "PLACE_INITIAL", "ROLL_DICE", "END_TURN", "DISCARD", "MOVE_ROBBER",
    "BUILD_ROAD", "BUILD_SETTLEMENT", "UPGRADE_CITY", "BUY_CARD", "PLAY_CARD",
    "CHOOSE_RESOURCES", "CHOOSE_RESOURCE", "END_CARD_EFFECT",
    "PROPOSE_TRADE", "ACCEPT_TRADE", "REJECT_TRADE", "CANCEL_TRADE",
    "BANK_TRADE",
})


class BlockingQueue:
    """Circular queue + condition variable (concurrency safe)."""

    def __init__(self):
        self._queue = CircularQueue(16)
        self._cond = threading.Condition()
        self._closed = False

    def put(self, item) -> None:
        with self._cond:
            self._queue.enqueue(item)
            self._cond.notify()

    def get(self):
        with self._cond:
            while self._queue.is_empty() and not self._closed:
                self._cond.wait()
            if self._queue.is_empty():
                return None
            return self._queue.dequeue()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def size(self) -> int:
        with self._cond:
            return self._queue.size()


class ClientSession:
    def __init__(self, sock: socket.socket, addr, server):
        self.sock = sock
        self.addr = addr
        self.server = server
        self.player_id = None
        self.token = None
        self.name = None
        self.alive = True
        self._send_lock = threading.Lock()
        # requestId -> already produced response (ACK / ERROR) for idempotency
        self.responses = HashTable(64)

    def send(self, message: dict) -> None:
        if not self.alive:
            return
        data = encode(message)
        with self._send_lock:
            try:
                self.sock.sendall(data)
            except OSError:
                self.alive = False

    def close(self) -> None:
        self.alive = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def __repr__(self):
        return f"ClientSession(addr={self.addr}, player={self.player_id})"


class CatanServer:
    def __init__(self, host="0.0.0.0", port=5050, num_players=4,
                 data_dir="data", seed=None, verbose=True, pause_timeout=180.0):
        self.host = host
        self.port = port
        self.num_players = num_players
        self.verbose = verbose
        self.pause_timeout = float(pause_timeout)
        self.game = Game(num_players, seed=seed)
        self.store = DataStore(data_dir)
        self.sessions = {}                # player id -> ClientSession
        self.profiles_by_pid = {}         # game player id -> PlayerProfile
        self.queue = BlockingQueue()
        self.running = False
        self.match_recorded = False
        self.event_cursor = 0
        self.ready = threading.Event()
        self._listener = None
        self._threads = []

    # ================================================================== #
    # lifecycle
    # ================================================================== #
    def start(self) -> None:
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind((self.host, self.port))
        self._listener.listen(8)
        self.port = self._listener.getsockname()[1]
        self.running = True
        self.ready.set()
        self._log(f"server listening on {self.host}:{self.port} "
                  f"({self.num_players} players, game {self.game.game_id})")
        processor = threading.Thread(target=self._process_loop, daemon=True)
        processor.start()
        watchdog = threading.Thread(target=self._watchdog_loop, daemon=True)
        watchdog.start()
        self._threads.extend([processor, watchdog])
        self._accept_loop()

    def serve_forever(self) -> None:
        self.start()

    def stop(self) -> None:
        self.running = False
        self.queue.close()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
        for session in list(self.sessions.values()):
            session.close()

    def _log(self, message: str) -> None:
        if self.verbose:
            print(f"[server] {message}", flush=True)

    # ================================================================== #
    # networking
    # ================================================================== #
    def _accept_loop(self) -> None:
        while self.running:
            try:
                sock, addr = self._listener.accept()
            except OSError:
                break
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            session = ClientSession(sock, addr, self)
            self._log(f"connection from {addr}")
            reader = threading.Thread(target=self._reader_loop, args=(session,), daemon=True)
            reader.start()
            self._threads.append(reader)

    def _reader_loop(self, session: ClientSession) -> None:
        reader = LineReader()
        while self.running and session.alive:
            try:
                chunk = session.sock.recv(4096)
            except OSError:
                break
            if not chunk:
                break
            for message in reader.feed(chunk):
                self.queue.put(("message", session, message))
        self.queue.put(("disconnect", session, None))

    # ================================================================== #
    # processing
    # ================================================================== #
    def _process_loop(self) -> None:
        while self.running:
            item = self.queue.get()
            if item is None:
                break
            kind, session, message = item
            try:
                if kind == "message":
                    self._handle_message(session, message)
                elif kind == "disconnect":
                    self._handle_disconnect(session)
                elif kind == "check":
                    self._check_pause_timeout()
            except Exception:  # never let one bad request kill the loop
                traceback.print_exc()

    def _watchdog_loop(self) -> None:
        """Periodically ask the processing thread to check the pause timeout."""
        while self.running:
            time.sleep(1.0)
            if self.running:
                self.queue.put(("check", None, None))

    def _check_pause_timeout(self) -> None:
        if self.game.phase != PAUSED or self.game.paused_at is None:
            return
        if time.time() - self.game.paused_at >= self.pause_timeout:
            self._log("paused match timed out; aborting without recording a result")
            self.game.abort()
            self._flush_events()
            self._broadcast_state()
            self._maybe_finish()

    def _handle_message(self, session: ClientSession, message: dict) -> None:
        mtype = str(message.get("type", ""))
        request_id = message.get("requestId")

        if mtype == "__INVALID__":
            self._error(session, request_id, "BAD_JSON", "پیام JSON نامعتبر است")
            return

        if mtype == "JOIN":
            self._handle_join(session, message)
            return
        if mtype == "RECONNECT":
            self._handle_reconnect(session, message)
            return

        if session.player_id is None:
            self._error(session, request_id, "NOT_JOINED", "ابتدا وارد بازی شوید")
            return

        mutating = mtype in MUTATING_MESSAGES
        if mutating and request_id is not None and session.responses.contains(request_id):
            # Duplicate of an already processed request: never execute twice,
            # just resend the original response.
            cached = session.responses.get(request_id)
            if cached is not None:
                session.send(cached)
            return

        if mtype == "LEADERBOARD":
            payload = message.get("payload") or {}
            k = payload.get("k")
            data = self.store.leaderboard(
                int(k) if k is not None else None,
                payload.get("minWins"),
                payload.get("maxWins"),
            )
            session.send({"type": "ACK", "requestId": request_id,
                          "version": self.game.version, "data": data})
            return

        if mtype == "REPORT":
            payload = message.get("payload") or {}
            data = self.store.report(
                payload.get("criterion", "end"),
                float(payload.get("start", 0.0)),
                float(payload["end"]) if payload.get("end") is not None else None,
            )
            session.send({"type": "ACK", "requestId": request_id,
                          "version": self.game.version, "data": data})
            return

        if mtype == "PROFILE":
            payload = message.get("payload") or {}
            profile = self.store.find_profile(payload.get("key"))
            if profile is None:
                self._error(session, request_id, "PROFILE_NOT_FOUND", "پروفایل یافت نشد")
            else:
                session.send({"type": "ACK", "requestId": request_id,
                              "version": self.game.version, "data": profile.to_dict()})
            return

        ok, result = self.game.handle(session.player_id, mtype, message.get("payload") or {})
        if not ok:
            error = result["error"]
            response = {
                "type": "ERROR",
                "requestId": request_id,
                "code": error["code"],
                "message": error["message"],
            }
            self._remember(session, mutating, request_id, response)
            session.send(response)
            return

        ack = {
            "type": "ACK",
            "requestId": request_id,
            "version": result["version"],
            "data": result.get("data"),
        }
        self._remember(session, mutating, request_id, ack)
        session.send(ack)
        self._flush_events()
        self._broadcast_state()
        self._maybe_finish()

    # ------------------------------------------------------------------ #
    def _remember(self, session: ClientSession, mutating: bool, request_id, response: dict) -> None:
        if not mutating or request_id is None:
            return
        if session.responses.size() > 512:
            session.responses.clear()
        session.responses.put(request_id, response)

    # ------------------------------------------------------------------ #
    def _handle_join(self, session: ClientSession, message: dict) -> None:
        request_id = message.get("requestId")
        payload = message.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        if session.player_id is not None:
            self._error(session, request_id, "ALREADY_JOINED", "شما قبلاً وارد شده‌اید")
            return
        if self.game.phase != LOBBY:
            self._error(session, request_id, "GAME_ALREADY_STARTED", "مسابقه آغاز شده است")
            return

        name = str(payload.get("name", "")).strip()
        player = None
        # reclaim a seat left by a disconnected lobby player with the same name
        for candidate in self.game.players:
            if candidate.name == name and not candidate.connected:
                player = candidate
                player.connected = True
                break
        if player is None:
            try:
                player = self.game.add_player(name)
            except Exception as error:  # GameError
                self._error(session, request_id, getattr(error, "code", "JOIN_FAILED"),
                            getattr(error, "message", str(error)))
                return

        session.player_id = player.id
        session.token = player.token
        session.name = player.name
        self.sessions[player.id] = session
        profile = self.store.get_or_create_profile(player.name)
        self.profiles_by_pid[player.id] = profile

        session.send({
            "type": "WELCOME",
            "requestId": request_id,
            "playerId": player.id,
            "token": player.token,
            "gameId": self.game.game_id,
            "numPlayers": self.game.num_players,
            "profile": profile.to_dict(),
        })
        self._flush_events()
        self._broadcast_state()

        if len(self.game.players) == self.game.num_players:
            try:
                self.game.start()
            except Exception as error:
                self._log(f"start failed: {error}")
                return
            self._flush_events()
            self._broadcast_state()
            self._log("game started")

    def _handle_reconnect(self, session: ClientSession, message: dict) -> None:
        request_id = message.get("requestId")
        payload = message.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        pid = payload.get("playerId")
        token = payload.get("token")
        if not isinstance(pid, int) or not (0 <= pid < len(self.game.players)):
            self._error(session, request_id, "UNKNOWN_PLAYER", "شناسهٔ بازیکن نامعتبر است")
            return
        player = self.game.players[pid]
        if player.token != token:
            self._error(session, request_id, "BAD_TOKEN", "توکن جلسه نامعتبر است")
            return

        old = self.sessions.get(pid)
        if old is not None and old is not session:
            old.close()
        session.player_id = pid
        session.token = token
        session.name = player.name
        self.sessions[pid] = session
        player.connected = True
        # continue only once every participant is back online
        if all(p.connected for p in self.game.players):
            self.game.resume()

        session.send({
            "type": "WELCOME",
            "requestId": request_id,
            "playerId": pid,
            "token": token,
            "gameId": self.game.game_id,
            "numPlayers": self.game.num_players,
            "profile": self.profiles_by_pid[pid].to_dict()
            if pid in self.profiles_by_pid else None,
            "reconnected": True,
        })
        self._flush_events()      # e.g. the RESUMED event after the last reconnect
        self._broadcast_state()

    def _handle_disconnect(self, session: ClientSession) -> None:
        session.alive = False
        if session.player_id is None:
            return
        # A reconnect may already have replaced this session; the stale
        # socket closing must not mark the player offline again.
        if self.sessions.get(session.player_id) is not session:
            return
        del self.sessions[session.player_id]
        if 0 <= session.player_id < len(self.game.players):
            player = self.game.players[session.player_id]
            player.connected = False
            if self.game.phase not in (LOBBY, FINISHED):
                self.game.pause()
        self._log(f"player {session.player_id} disconnected")
        self._flush_events()  # e.g. the PAUSED event emitted above
        self._broadcast_state()

    # ------------------------------------------------------------------ #
    def _flush_events(self) -> None:
        while self.event_cursor < self.game.events.size():
            event = self.game.events[self.event_cursor]
            self.event_cursor += 1
            if event["public"]:
                for session in list(self.sessions.values()):
                    session.send({"type": "EVENT_LOG", "event": event})
            elif event.get("recipients"):
                for pid in event["recipients"]:
                    session = self.sessions.get(pid)
                    if session is not None:
                        session.send({"type": "EVENT_LOG", "event": event})

    def _broadcast_state(self) -> None:
        for pid, session in list(self.sessions.items()):
            if session.alive:
                session.send({
                    "type": "STATE_UPDATE",
                    "version": self.game.version,
                    "state": self.game.state_for(pid),
                })

    def _maybe_finish(self) -> None:
        if self.game.phase != FINISHED or self.match_recorded:
            return
        self.match_recorded = True
        result = self.game.match_result
        if result is not None:
            self.store.record_match(result, self.profiles_by_pid)
            payload = result.to_dict()
        else:
            payload = {}
        for session in list(self.sessions.values()):
            session.send({"type": "MATCH_FINISHED", "result": payload,
                          "aborted": result is None,
                          "leaderboard": self.store.leaderboard(10)})
        self._log(f"match finished, winner={self.game.winner}")

    def _error(self, session: ClientSession, request_id, code: str, message: str) -> None:
        session.send({
            "type": "ERROR",
            "requestId": request_id,
            "code": code,
            "message": message,
        })
