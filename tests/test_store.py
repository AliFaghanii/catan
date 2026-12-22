"""Tests for local JSON persistence, the AVL ranking and the report queries."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.models import MatchResult, PlayerProfile  # noqa: E402
from server.store import DataStore, rank_key  # noqa: E402


def make_result(match_id, start, end, winner, final_points, names=None):
    participants = list(final_points.keys())
    return MatchResult(
        match_id, start, end, winner, participants, final_points,
        trade_count=2, turn_count=15, finished=True, names=names,
    )


class StoreTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="catan_store_")
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name

    def new_store(self, subdir=""):
        path = os.path.join(self.dir, subdir) if subdir else self.dir
        return DataStore(path)


class ProfileTests(StoreTestBase):
    def test_profiles_are_created_once_and_found_by_id_or_name(self):
        store = self.new_store()
        self.assertEqual(store.stats(), {
            "profiles": 0, "matches": 0, "rankingSize": 0, "rankingHeight": 0,
        })

        ali = store.get_or_create_profile("Ali")
        self.assertIsInstance(ali, PlayerProfile)
        self.assertEqual(ali.id, 1)
        self.assertEqual(ali.to_dict(), {
            "id": 1, "name": "Ali", "matches": 0, "wins": 0, "totalPoints": 0,
        })
        self.assertIs(store.get_or_create_profile("Ali"), ali)
        sara = store.get_or_create_profile("Sara")
        self.assertEqual(sara.id, 2)
        self.assertIsNot(store.get_or_create_profile("Ali"), sara)

        self.assertIs(store.find_profile(1), ali)
        self.assertIs(store.find_profile("Ali"), ali)
        self.assertIs(store.find_profile("Sara"), sara)
        self.assertIsNone(store.find_profile("Sara "))
        self.assertIsNone(store.find_profile(99))
        self.assertIsNone(store.find_profile("Nobody"))
        self.assertEqual(store.stats()["rankingSize"], 2)
        self.assertEqual(store.ranking.size(), 2)

    def test_profiles_survive_restart_and_next_id_continues(self):
        store = self.new_store()
        ali = store.get_or_create_profile("Ali")
        sara = store.get_or_create_profile("Sara")
        ali.wins = 3
        ali.matches = 5
        ali.total_points = 34
        store.ranking.delete(rank_key(ali))
        store.ranking.insert(rank_key(ali), ali)
        store.save()

        raw = json.loads(Path(store.profiles_path).read_text(encoding="utf-8"))
        self.assertEqual(raw, [
            {"id": 1, "name": "Ali", "matches": 5, "wins": 3, "totalPoints": 34},
            {"id": 2, "name": "Sara", "matches": 0, "wins": 0, "totalPoints": 0},
        ])

        reloaded = self.new_store()
        restored_ali = reloaded.find_profile("Ali")
        restored_sara = reloaded.find_profile("Sara")
        self.assertEqual(restored_ali.to_dict(), ali.to_dict())
        self.assertEqual(restored_sara.to_dict(), sara.to_dict())
        self.assertIs(reloaded.get_or_create_profile("Ali"), restored_ali)
        self.assertEqual([entry["profile"]["name"] for entry in reloaded.leaderboard()],
                         ["Ali", "Sara"])
        self.assertEqual([entry["rank"] for entry in reloaded.leaderboard()], [1, 2])
        self.assertEqual(reloaded.stats()["profiles"], 2)
        self.assertEqual(reloaded.stats()["rankingSize"], 2)

        new_player = reloaded.get_or_create_profile("Reza")
        self.assertEqual(new_player.id, 3)
        self.assertEqual(reloaded.find_profile(3).name, "Reza")

    def test_corrupt_or_missing_files_load_as_empty(self):
        sub = os.path.join(self.dir, "broken")
        os.makedirs(sub)
        Path(sub, "profiles.json").write_text("{not json", encoding="utf-8")
        Path(sub, "matches.json").write_text("[broken", encoding="utf-8")
        store = DataStore(sub)
        self.assertEqual(store.stats(), {
            "profiles": 0, "matches": 0, "rankingSize": 0, "rankingHeight": 0,
        })
        self.assertEqual(store.get_or_create_profile("Ali").id, 1)


class RankingTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.store = self.new_store()
        for name in ("Ali", "Sara", "Reza", "Mina", "Omid"):
            self.store.get_or_create_profile(name)
        by_pid = {pid: self.store.find_profile(pid) for pid in (1, 2, 3, 4)}
        self.matches = [
            make_result("m1", 100.0, 200.0, 1, {1: 10, 2: 8, 3: 6, 4: 4}),
            make_result("m2", 200.0, 300.0, 2, {1: 5, 2: 10, 3: 7, 4: 6}),
            make_result("m3", 300.0, 400.0, 2, {1: 3, 2: 10, 3: 12, 4: 9}),
            make_result("m4", 400.0, 500.0, 1, {1: 10, 2: 2, 3: 3, 4: 4}),
        ]
        for result in self.matches:
            self.assertTrue(self.store.record_match(result, by_pid), result.match_id)

    def ids(self, entries):
        return [entry["profile"]["id"] for entry in entries]

    def test_record_match_updates_profiles_and_duplicate_is_rejected(self):
        expected = {
            1: {"matches": 4, "wins": 2, "totalPoints": 28},
            2: {"matches": 4, "wins": 2, "totalPoints": 30},
            3: {"matches": 4, "wins": 0, "totalPoints": 28},
            4: {"matches": 4, "wins": 0, "totalPoints": 23},
            5: {"matches": 0, "wins": 0, "totalPoints": 0},
        }
        for pid, values in expected.items():
            profile = self.store.find_profile(pid)
            self.assertEqual(
                {"matches": profile.matches, "wins": profile.wins,
                 "totalPoints": profile.total_points},
                values,
            )
        self.assertEqual(self.store.matches.size(), 4)
        self.assertTrue(self.store.has_match("m1"))
        self.assertFalse(self.store.has_match("m9"))

        by_pid = {pid: self.store.find_profile(pid) for pid in (1, 2, 3, 4)}
        self.assertFalse(self.store.record_match(
            make_result("m2", 0.0, 1.0, 3, {1: 0, 2: 0, 3: 10, 4: 0}), by_pid))
        self.assertEqual(self.store.find_profile(3).wins, 0)
        self.assertEqual(self.store.find_profile(3).matches, 4)
        self.assertEqual(self.store.matches.size(), 4)
        self.assertEqual(self.ids(self.store.leaderboard()), [2, 1, 3, 4, 5])

        # the stored file has four matches, not five
        raw = json.loads(Path(self.store.matches_path).read_text(encoding="utf-8"))
        self.assertEqual([item["matchId"] for item in raw], ["m1", "m2", "m3", "m4"])

    def test_leaderboard_order_k_and_keys(self):
        self.assertEqual(rank_key(self.store.find_profile(2)), (-2, -30, 2))
        entries = self.store.leaderboard()
        self.assertEqual(self.ids(entries), [2, 1, 3, 4, 5])
        self.assertEqual([e["rank"] for e in entries], [1, 2, 3, 4, 5])
        self.assertEqual([e["profile"]["wins"] for e in entries], [2, 2, 0, 0, 0])
        self.assertEqual([e["profile"]["totalPoints"] for e in entries], [30, 28, 28, 23, 0])
        self.assertEqual(entries[0]["profile"]["name"], "Sara")

        self.assertEqual(self.ids(self.store.leaderboard(3)), [2, 1, 3])
        self.assertEqual([e["rank"] for e in self.store.leaderboard(3)], [1, 2, 3])
        self.assertEqual(len(self.store.leaderboard(None)), 5)
        self.assertEqual(self.store.leaderboard(0), [])
        self.assertEqual(len(self.store.leaderboard(10)), 5)

    def test_leaderboard_win_range_filters_keep_global_rank(self):
        self.assertEqual(self.ids(self.store.leaderboard(min_wins=2)), [2, 1])
        self.assertEqual([e["rank"] for e in self.store.leaderboard(min_wins=2)], [1, 2])

        entries = self.store.leaderboard(max_wins=1)
        self.assertEqual(self.ids(entries), [3, 4, 5])
        self.assertEqual([e["rank"] for e in entries], [3, 4, 5])

        self.assertEqual(self.ids(self.store.leaderboard(min_wins=2, max_wins=2)), [2, 1])
        self.assertEqual(self.ids(self.store.leaderboard(min_wins=1, max_wins=1)), [])
        self.assertEqual(self.ids(self.store.leaderboard(max_wins=0)), [3, 4, 5])
        self.assertEqual(self.store.leaderboard(min_wins=3), [])

        # k cuts the filtered result; the ranks are still the global positions
        filtered = self.store.leaderboard(k=2, min_wins=1)
        self.assertEqual(self.ids(filtered), [2, 1])
        filtered = self.store.leaderboard(k=1, max_wins=0)
        self.assertEqual(self.ids(filtered), [3])
        self.assertEqual(filtered[0]["rank"], 3)
        self.assertEqual(self.ids(self.store.leaderboard(k=3, min_wins=0)), [2, 1, 3])

        # the filter only reads the tree; full ranking is unchanged
        self.assertEqual(self.ids(self.store.leaderboard()), [2, 1, 3, 4, 5])

    def test_leaderboard_survives_reload_and_further_matches(self):
        names = {1: "Ali", 2: "Sara", 3: "Reza", 4: "Mina"}
        self.matches[-1].names.update(names)
        self.store.matches.set(self.store.matches.size() - 1, self.matches[-1])
        self.store.save()

        reloaded = self.new_store()
        self.assertEqual(self.ids(reloaded.leaderboard()), [2, 1, 3, 4, 5])
        self.assertEqual([e["rank"] for e in reloaded.leaderboard(max_wins=0)], [3, 4, 5])
        self.assertEqual(reloaded.stats()["matches"], 4)
        self.assertEqual(reloaded.matches.size(), 4)
        self.assertEqual(reloaded.matches[0].final_points, {1: 10, 2: 8, 3: 6, 4: 4})
        self.assertEqual(reloaded.matches[0].names, {})
        self.assertEqual(reloaded.matches[3].names, names)

        # raw JSON always stores object keys as strings
        raw = json.loads(Path(reloaded.matches_path).read_text(encoding="utf-8"))
        self.assertEqual(list(raw[0]["finalPoints"].keys()), ["1", "2", "3", "4"])
        self.assertEqual(raw[3]["names"], {"1": "Ali", "2": "Sara",
                                           "3": "Reza", "4": "Mina"})

        # a new match after the reload updates the restored AVL ranking
        by_pid = {pid: reloaded.find_profile(pid) for pid in (1, 2, 3, 4)}
        self.assertTrue(reloaded.record_match(
            make_result("m5", 500.0, 600.0, 4, {1: 1, 2: 2, 3: 3, 4: 10}), by_pid))
        entries = reloaded.leaderboard()
        # p4 now has one win and 33 points, so it overtakes p3 (0 wins, 31 points)
        self.assertEqual([e["profile"]["id"] for e in entries], [2, 1, 4, 3, 5])
        self.assertEqual(entries[2]["profile"]["wins"], 1)
        self.assertEqual(entries[2]["profile"]["totalPoints"], 33)
        self.assertEqual(entries[2]["profile"]["matches"], 5)
        self.assertEqual(entries[2]["rank"], 3)
        self.assertEqual(entries[3]["profile"]["totalPoints"], 31)
        self.assertEqual(entries[3]["profile"]["wins"], 0)
        self.assertEqual(entries[0]["profile"]["wins"], 2)


class ReportTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.store = self.new_store()
        self.records = [
            make_result("A", 290.0, 300.0, 1, {1: 10, 2: 5}),       # duration 10
            make_result("B", 95.0, 100.0, 2, {1: 4, 2: 10}),        # duration 5
            make_result("C", 190.0, 200.0, 1, {1: 10, 2: 7}),       # duration 10
            make_result("D", 290.0, 300.0, 3, {1: 3, 2: 2, 3: 10}), # duration 10
            make_result("E", 30.0, 50.0, 2, {1: 1, 2: 10}),         # duration 20
        ]
        # append directly so that equal keys are stored in a known, unsorted order
        for record in self.records:
            self.store.matches.append(record)

    def ids(self, rows):
        return [row["matchId"] for row in rows]

    def test_report_by_end_time_is_stable_and_inclusive(self):
        rows = self.store.report("end", start=0.0, end=None)
        self.assertEqual(self.ids(rows), ["E", "B", "C", "A", "D"])
        self.assertEqual([row["endTime"] for row in rows], [50.0, 100.0, 200.0, 300.0, 300.0])
        # A and D tie on endTime: their original order is preserved
        self.assertEqual(self.ids(self.store.report("end", 100.0, 300.0)),
                         ["B", "C", "A", "D"])
        self.assertEqual(self.ids(self.store.report("end", 100.0, 299.0)),
                         ["B", "C"])
        self.assertEqual(self.ids(self.store.report("end", 300.0, 300.0)), ["A", "D"])
        self.assertEqual(self.ids(self.store.report("end", 101.0, 199.0)), [])
        self.assertEqual(self.ids(self.store.report("end", 0.0, 49.0)), [])
        self.assertEqual(self.ids(self.store.report("end", 50.0, 50.0)), ["E"])
        self.assertEqual(self.ids(self.store.report("end", 10.0, None)), ["E", "B", "C", "A", "D"])

        # default criterion is "end" and start defaults to 0
        self.assertEqual(self.ids(self.store.report()), ["E", "B", "C", "A", "D"])

    def test_report_by_duration_is_stable_and_inclusive(self):
        rows = self.store.report("duration", start=0.0, end=None)
        self.assertEqual(self.ids(rows), ["B", "A", "C", "D", "E"])
        self.assertEqual([row["duration"] for row in rows], [5.0, 10.0, 10.0, 10.0, 20.0])
        # A, C, D all have duration 10 and keep their original relative order
        self.assertEqual(self.ids(self.store.report("duration", 10.0, 10.0)),
                         ["A", "C", "D"])
        self.assertEqual(self.ids(self.store.report("duration", 5.0, 10.0)),
                         ["B", "A", "C", "D"])
        self.assertEqual(self.ids(self.store.report("duration", 11.0, 19.0)), [])
        self.assertEqual(self.ids(self.store.report("duration", 20.0, 20.0)), ["E"])
        self.assertEqual(self.ids(self.store.report("duration", 6.0, None)),
                         ["A", "C", "D", "E"])

    def test_report_returns_copies_and_never_reorders_history(self):
        rows = self.store.report("duration")
        self.assertEqual(self.ids(self.store.all_matches()), ["A", "B", "C", "D", "E"])
        self.assertEqual([m.match_id for m in self.store.matches],
                         ["A", "B", "C", "D", "E"])
        rows[0]["winner"] = 99
        self.assertEqual(self.store.matches[1].winner, 2)
        self.assertIsInstance(rows[0], dict)
        self.assertEqual(self.store.matches[0].match_id, "A")

        # a loaded store reports the same rows
        self.store.save()
        reloaded = self.new_store()
        self.assertEqual(self.ids(reloaded.report("duration")),
                         ["B", "A", "C", "D", "E"])
        self.assertEqual(reloaded.stats()["matches"], 5)


if __name__ == "__main__":
    unittest.main()
