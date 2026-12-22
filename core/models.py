"""Domain objects shared by the rules engine, the server and the client."""

import time

from .constants import (
    CITIES_PER_PLAYER,
    PLAYER_COLORS,
    RESOURCES,
    RESOURCE_COUNT,
    ROADS_PER_PLAYER,
    SETTLEMENTS_PER_PLAYER,
)


class GameError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class DevCard:
    __slots__ = ("type", "turn_bought")

    def __init__(self, card_type: str, turn_bought: int):
        self.type = card_type
        self.turn_bought = turn_bought

    def to_dict(self):
        return {"type": self.type, "turnBought": self.turn_bought}


class Player:
    __slots__ = (
        "id", "name", "resources", "dev_cards", "roads_left", "settlements_left",
        "cities_left", "knights_played", "connected", "token", "color",
        "cards_played_this_turn", "deferred_yop",
    )

    def __init__(self, pid: int, name: str):
        self.id = pid
        self.name = name
        self.resources = [0] * RESOURCE_COUNT
        self.dev_cards = []
        self.roads_left = ROADS_PER_PLAYER
        self.settlements_left = SETTLEMENTS_PER_PLAYER
        self.cities_left = CITIES_PER_PLAYER
        self.knights_played = 0
        self.connected = True
        self.token = None
        self.color = PLAYER_COLORS[pid % len(PLAYER_COLORS)]
        self.cards_played_this_turn = 0
        self.deferred_yop = False

    # ------------------------------------------------------------------ #
    def resource_total(self) -> int:
        return sum(self.resources)

    def dev_count(self) -> int:
        return len(self.dev_cards)

    def victory_point_cards(self) -> int:
        return sum(1 for card in self.dev_cards if card.type == "victory_point")

    def playable_cards(self, turn_no: int):
        return [
            card for card in self.dev_cards
            if card.type != "victory_point" and card.turn_bought < turn_no
        ]

    def to_private_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "color": self.color,
            "resources": list(self.resources),
            "devCards": [card.to_dict() for card in self.dev_cards],
            "pieces": {
                "roads": self.roads_left,
                "settlements": self.settlements_left,
                "cities": self.cities_left,
            },
            "knightsPlayed": self.knights_played,
            "connected": self.connected,
            "cardsPlayedThisTurn": self.cards_played_this_turn,
            "deferredYearOfPlenty": self.deferred_yop,
        }

    def to_public_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "color": self.color,
            "resourceCount": self.resource_total(),
            "devCount": self.dev_count(),
            "pieces": {
                "roads": self.roads_left,
                "settlements": self.settlements_left,
                "cities": self.cities_left,
            },
            "knightsPlayed": self.knights_played,
            "connected": self.connected,
        }


class Trade:
    __slots__ = ("id", "proposer", "receiver", "give", "want", "status", "turn")

    def __init__(self, trade_id, proposer, receiver, give, want, turn):
        self.id = trade_id
        self.proposer = proposer
        self.receiver = receiver
        self.give = list(give)
        self.want = list(want)
        self.status = "open"
        self.turn = turn

    def to_dict(self):
        return {
            "id": self.id,
            "proposer": self.proposer,
            "receiver": self.receiver,
            "give": list(self.give),
            "want": list(self.want),
            "status": self.status,
        }


class MatchResult:
    __slots__ = (
        "match_id", "start_time", "end_time", "duration", "winner",
        "participants", "final_points", "trade_count", "turn_count", "finished",
        "names",
    )

    def __init__(self, match_id, start_time, end_time, winner, participants,
                 final_points, trade_count, turn_count, finished=True, names=None):
        self.match_id = match_id
        self.start_time = start_time
        self.end_time = end_time
        self.duration = max(0.0, end_time - start_time)
        self.winner = winner
        self.participants = list(participants)
        self.final_points = dict(final_points)
        self.trade_count = trade_count
        self.turn_count = turn_count
        self.finished = finished
        self.names = dict(names) if names else {}

    def to_dict(self):
        return {
            "matchId": self.match_id,
            "startTime": self.start_time,
            "endTime": self.end_time,
            "duration": self.duration,
            "winner": self.winner,
            "participants": list(self.participants),
            "finalPoints": dict(self.final_points),
            "tradeCount": self.trade_count,
            "turnCount": self.turn_count,
            "finished": self.finished,
            "names": dict(self.names),
        }

    @staticmethod
    def from_dict(raw: dict):
        # JSON object keys are always strings: restore the integer player ids
        # used everywhere else in the engine so a loaded record equals a live
        # one (and record_match can look points up by integer pid).
        final_points = {}
        for key, value in (raw.get("finalPoints") or {}).items():
            try:
                final_points[int(key)] = value
            except (TypeError, ValueError):
                final_points[key] = value
        names = {}
        for key, value in (raw.get("names") or {}).items():
            try:
                names[int(key)] = value
            except (TypeError, ValueError):
                names[key] = value
        return MatchResult(
            raw.get("matchId", ""),
            float(raw.get("startTime", 0.0)),
            float(raw.get("endTime", 0.0)),
            raw.get("winner"),
            raw.get("participants", []),
            final_points,
            int(raw.get("tradeCount", 0)),
            int(raw.get("turnCount", 0)),
            bool(raw.get("finished", True)),
            names,
        )


class PlayerProfile:
    __slots__ = ("id", "name", "matches", "wins", "total_points")

    def __init__(self, pid, name, matches=0, wins=0, total_points=0):
        self.id = pid
        self.name = name
        self.matches = matches
        self.wins = wins
        self.total_points = total_points

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "matches": self.matches,
            "wins": self.wins,
            "totalPoints": self.total_points,
        }

    @staticmethod
    def from_dict(raw: dict):
        return PlayerProfile(
            raw.get("id"),
            raw.get("name", ""),
            int(raw.get("matches", 0)),
            int(raw.get("wins", 0)),
            int(raw.get("totalPoints", 0)),
        )


def now() -> float:
    return time.time()
