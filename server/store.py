"""Local file persistence: player profiles, match history and rankings.

* profiles are looked up by name with a hand written hash table,
* the ranking is kept in an AVL tree keyed by ``(-wins, -points, id)`` so an
  in-order traversal is already the leaderboard,
* reports sort a *copy* of the history with merge sort and answer time range
  queries with binary search.
"""

import json
from pathlib import Path

from core.algorithms.binary_search import lower_bound, upper_bound
from core.algorithms.merge_sort import merge_sort
from core.ds.avl_tree import AVLTree
from core.ds.dynamic_array import DynamicArray
from core.ds.hash_table import HashTable
from core.models import MatchResult, PlayerProfile


def rank_key(profile: PlayerProfile):
    return (-profile.wins, -profile.total_points, profile.id)


class DataStore:
    def __init__(self, data_dir="data"):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.profiles_path = self.data_dir / "profiles.json"
        self.matches_path = self.data_dir / "matches.json"

        self.profiles = HashTable()      # profile id -> PlayerProfile
        self.by_name = HashTable()       # name -> PlayerProfile
        self.ranking = AVLTree()         # rank_key -> PlayerProfile
        self.matches = DynamicArray()    # MatchResult in registration order
        self._next_id = 1
        self.load()

    # ================================================================== #
    # persistence
    # ================================================================== #
    def load(self) -> None:
        if self.profiles_path.exists():
            try:
                raw = json.loads(self.profiles_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                raw = []
            for item in raw:
                profile = PlayerProfile.from_dict(item)
                self.profiles.put(profile.id, profile)
                self.by_name.put(profile.name, profile)
                self.ranking.insert(rank_key(profile), profile)
                self._next_id = max(self._next_id, int(profile.id) + 1)

        if self.matches_path.exists():
            try:
                raw = json.loads(self.matches_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                raw = []
            for item in raw:
                self.matches.append(MatchResult.from_dict(item))

    def save(self) -> None:
        profiles = [p.to_dict() for p in self.profiles.values()]
        self.profiles_path.write_text(
            json.dumps(profiles, ensure_ascii=False, indent=2), encoding="utf-8")
        matches = [m.to_dict() for m in self.matches]
        self.matches_path.write_text(
            json.dumps(matches, ensure_ascii=False, indent=2), encoding="utf-8")

    # ================================================================== #
    # profiles
    # ================================================================== #
    def get_or_create_profile(self, name: str) -> PlayerProfile:
        profile = self.by_name.get(name)
        if profile is not None:
            return profile
        profile = PlayerProfile(self._next_id, name)
        self._next_id += 1
        self.profiles.put(profile.id, profile)
        self.by_name.put(profile.name, profile)
        self.ranking.insert(rank_key(profile), profile)
        self.save()
        return profile

    def find_profile(self, key):
        if isinstance(key, int):
            return self.profiles.get(key)
        return self.by_name.get(str(key))

    # ================================================================== #
    # match history
    # ================================================================== #
    def has_match(self, match_id: str) -> bool:
        for result in self.matches:
            if result.match_id == match_id:
                return True
        return False

    def record_match(self, result: MatchResult, profiles_by_pid: dict) -> bool:
        if self.has_match(result.match_id):
            return False
        for pid, profile in profiles_by_pid.items():
            old_key = rank_key(profile)
            profile.matches += 1
            profile.total_points += int(result.final_points.get(pid, 0))
            if result.winner == pid:
                profile.wins += 1
            self.ranking.delete(old_key)
            self.ranking.insert(rank_key(profile), profile)
        self.matches.append(result)
        self.save()
        return True

    # ================================================================== #
    # queries
    # ================================================================== #
    def leaderboard(self, k=None, min_wins=None, max_wins=None) -> list:
        """Ranking entries in order.

        ``k`` limits the number of returned entries (``None`` returns all).
        With ``min_wins``/``max_wins`` every player whose win count lies in
        the given inclusive range is returned (still cut to ``k`` if given);
        ranks remain their global ranking positions.
        """
        if min_wins is None and max_wins is None:
            entries = (self.ranking.top_k(k) if k is not None
                       else self.ranking.in_order())
        else:
            # key = (-wins, -points, id): wins in [min, max] is a contiguous
            # key range, found in O(log n + result) by the AVL range query.
            big = 10 ** 18
            low = (-max_wins if max_wins is not None else -big, -big, -big)
            high = (-min_wins if min_wins is not None else big, big, big)
            entries = self.ranking.range_query(low, high)
            if k is not None:
                entries = entries[:max(0, int(k))]

        rank_offset = (self.ranking.count_less(entries[0][0]) if entries else 0)
        return [
            {
                "rank": rank_offset + index + 1,
                "profile": profile.to_dict(),
            }
            for index, (_, profile) in enumerate(entries)
        ]

    def report(self, criterion: str = "end", start: float = 0.0, end: float = None) -> list:
        if end is None:
            end = float("inf")
        records = self.matches.to_list()
        if criterion == "duration":
            key = lambda item: item.duration
        else:
            key = lambda item: item.end_time
        ordered = merge_sort(records, key=key)
        low = lower_bound(ordered, start, key=key)
        high = upper_bound(ordered, end, key=key)
        return [record.to_dict() for record in ordered[low:high]]

    def all_matches(self) -> list:
        return [record.to_dict() for record in self.matches]

    def stats(self) -> dict:
        return {
            "profiles": self.profiles.size(),
            "matches": self.matches.size(),
            "rankingSize": self.ranking.size(),
            "rankingHeight": self.ranking.height(),
        }
