"""Shared constants of the Catan rules implemented by this project."""

# Resource order used by every array in the project (the document requires one
# single consistent order).
RESOURCES = ("wood", "brick", "wheat", "wool", "ore")
WOOD, BRICK, WHEAT, WOOL, ORE = 0, 1, 2, 3, 4
RESOURCE_COUNT = 5

RESOURCE_FA = {
    "wood": "چوب",
    "brick": "آجر",
    "wheat": "گندم",
    "wool": "پشم",
    "ore": "سنگ معدن",
}

TILE_TYPES = ("forest", "hills", "field", "pasture", "mountains", "desert")
TILE_FA = {
    "forest": "جنگل",
    "hills": "تپه",
    "field": "مزرعه",
    "pasture": "چراگاه",
    "mountains": "کوهستان",
    "desert": "بیابان",
}
TILE_COLORS = {
    "forest": "#2d6a4f",
    "hills": "#b5651d",
    "field": "#d9a521",
    "pasture": "#74c69d",
    "mountains": "#8d99ae",
    "desert": "#e9d8a6",
}
TILE_RESOURCE = {
    "forest": WOOD,
    "hills": BRICK,
    "field": WHEAT,
    "pasture": WOOL,
    "mountains": ORE,
    "desert": None,
}
# 19 tiles: 4 forest, 3 hills, 4 field, 4 pasture, 3 mountains, 1 desert
TILE_SUPPLY = {
    "forest": 4,
    "hills": 3,
    "field": 4,
    "pasture": 4,
    "mountains": 3,
    "desert": 1,
}

# 18 number tokens: 2 and 12 once, everything else twice.
NUMBER_TOKENS = [2, 12] + [n for n in (3, 4, 5, 6, 8, 9, 10, 11) for _ in range(2)]

# Building costs, indexed by resource id.  A road costs ``weight`` of wood and
# ``weight`` of brick, handled separately.
COST_SETTLEMENT = {WOOD: 1, BRICK: 1, WHEAT: 1, WOOL: 1}
COST_CITY = {ORE: 2, WHEAT: 3}
COST_CARD = {ORE: 1, WHEAT: 1, WOOL: 1}

BANK_START = 5          # units of each resource in the bank
ROADS_PER_PLAYER = 5
SETTLEMENTS_PER_PLAYER = 5
CITIES_PER_PLAYER = 4
WIN_POINTS = 10
LONGEST_ROAD_MIN = 5
LARGEST_ARMY_MIN = 3
VICTORY_POINT_CARDS = 5

# Development deck: 14 knights, 2 road building, 2 year of plenty,
# 2 monopoly, 5 victory point = 25 cards.
DEV_CARD_SUPPLY = {
    "knight": 14,
    "road_building": 2,
    "year_of_plenty": 2,
    "monopoly": 2,
    "victory_point": 5,
}
DEV_CARD_FA = {
    "knight": "شوالیه",
    "road_building": "ساخت جاده",
    "year_of_plenty": "فراوانی سال",
    "monopoly": "انحصار",
    "victory_point": "امتیاز پیروزی",
}

# Player colours for the GUI / logs.
PLAYER_COLORS = ["#d62828", "#1d4ed8", "#f8fafc", "#f77f00"]
PLAYER_COLOR_NAMES_FA = ["قرمز", "آبی", "سفید", "نارنجی"]

# Phases of the state machine.
LOBBY = "LOBBY"
SETUP_FORWARD = "SETUP_FORWARD"
SETUP_REVERSE = "SETUP_REVERSE"
WAIT_ROLL = "WAIT_ROLL"
DISCARD = "DISCARD"
ROBBER = "ROBBER"
ACTION = "ACTION"
TRADE_PENDING = "TRADE_PENDING"
CARD_PENDING = "CARD_PENDING"
PAUSED = "PAUSED"
FINISHED = "FINISHED"

ALL_PHASES = (
    LOBBY, SETUP_FORWARD, SETUP_REVERSE, WAIT_ROLL, DISCARD, ROBBER,
    ACTION, TRADE_PENDING, CARD_PENDING, PAUSED, FINISHED,
)
