"""Benchmarks for the hand-written data structures and algorithms of the
Catan project, followed by a complexity analysis table.

Run:  python tools/benchmark.py            (full run, a few seconds)
      python tools/benchmark.py --quick    (smaller sizes for a fast check)

Every measurement times the actual project implementation from ``core`` (and
the store/report layer built on top of it), prints observed timings for
several input sizes and, at the end, the asymptotic analysis table.
"""

import argparse
import math
import os
import random
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from core.algorithms.bfs import bfs  # noqa: E402
from core.algorithms.binary_search import lower_bound, upper_bound  # noqa: E402
from core.algorithms.dijkstra import dijkstra  # noqa: E402
from core.algorithms.merge_sort import merge_sort  # noqa: E402
from core.board import board_stats  # noqa: E402
from core.constants import ACTION, BANK_START, RESOURCE_COUNT  # noqa: E402
from core.ds.avl_tree import AVLTree  # noqa: E402
from core.ds.circular_queue import CircularQueue  # noqa: E402
from core.ds.dynamic_array import DynamicArray  # noqa: E402
from core.ds.graph import Graph  # noqa: E402
from core.ds.hash_table import HashTable  # noqa: E402
from core.ds.min_heap import MinHeap  # noqa: E402
from core.ds.singly_linked_list import SinglyLinkedList  # noqa: E402
from core.ds.stack import Stack  # noqa: E402
from core.game import Game  # noqa: E402
from core.models import MatchResult  # noqa: E402
from server.store import DataStore  # noqa: E402

QUICK = False


def section(title):
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def header(columns, widths):
    print("  ".join(str(col).rjust(width) if index else str(col).ljust(width)
                    for index, (col, width) in enumerate(zip(columns, widths))))
    print("  ".join("-" * width for width in widths))


def row(values, widths):
    print("  ".join(str(value).rjust(width) if index else str(value).ljust(width)
                    for index, (value, width) in enumerate(zip(values, widths))))


def timed(function, repeat=1):
    """Return (best seconds, result) over ``repeat`` runs."""
    best = float("inf")
    result = None
    for _ in range(repeat):
        started = time.perf_counter()
        result = function()
        elapsed = time.perf_counter() - started
        if elapsed < best:
            best = elapsed
    return best, result


def micros(seconds, operations):
    return seconds * 1_000_000.0 / operations if operations else 0.0


# ====================================================================== #
# linear data structures
# ====================================================================== #
def bench_linear():
    section("1) Linear structures: DynamicArray, Stack, CircularQueue, SinglyLinkedList")
    sizes = (2_000, 8_000, 32_000) if QUICK else (10_000, 50_000, 200_000)

    header(("n", "DynamicArray append (ms)", "per op (us)", "capacity", "Stack push+pop (ms)",
            "per op (us)", "Queue enq+deq (ms)", "per op (us)"),
           (10, 24, 11, 10, 24, 11, 24, 11))
    for n in sizes:
        t_da, array = timed(lambda: build_dynamic_array(n), 3)
        t_st, stack = timed(lambda: exercise_stack(n), 3)
        t_qu, queue = timed(lambda: exercise_queue(n), 3)
        assert array.size() == n and array.capacity() >= n
        assert stack.is_empty() and queue.is_empty()
        row((n, f"{t_da * 1000:.2f}", f"{micros(t_da, n):.3f}", array.capacity(),
             f"{t_st * 1000:.2f}", f"{micros(t_st, 2 * n):.3f}",
             f"{t_qu * 1000:.2f}", f"{micros(t_qu, 2 * n):.3f}"),
            (10, 24, 11, 10, 24, 11, 24, 11))

    print()
    header(("n", "LinkedList prepend (ms)", "per prepend (us)", "find missing (us)",
            "find head (us)"), (10, 25, 17, 19, 16))
    for n in ((500, 1_500, 4_000) if QUICK else (1_000, 4_000, 16_000)):
        def build_list(count=n):
            linked = SinglyLinkedList()
            for value in range(count):
                linked.prepend(value, value)
            return linked

        t_pre, linked = timed(build_list, 3)
        probes = 200
        t_miss, _ = timed(lambda: [linked.find(-1) for _ in range(probes)], 3)
        t_last, _ = timed(lambda: [linked.find(0) for _ in range(probes)], 3)
        assert linked.size() == n and linked.find(n - 1) is not None
        row((n, f"{t_pre * 1000:.2f}", f"{micros(t_pre, n):.3f}",
             f"{micros(t_miss, probes):.2f}", f"{micros(t_last, probes):.2f}"),
            (10, 25, 17, 19, 16))


def build_dynamic_array(n):
    array = DynamicArray()
    for value in range(n):
        array.append(value)
    return array


def exercise_stack(n):
    stack = Stack(n + 2)
    for value in range(n):
        stack.push(value)
    for _ in range(n):
        stack.pop()
    return stack


def exercise_queue(n):
    queue = CircularQueue(8)
    for value in range(n):
        queue.enqueue(value)
    for _ in range(n):
        queue.dequeue()
    return queue


# ====================================================================== #
# hash table, heap, AVL
# ====================================================================== #
def bench_hash_table():
    section("2) HashTable with separate chaining and rehashing (string keys)")
    sizes = (1_000, 4_000, 16_000) if QUICK else (2_000, 8_000, 32_000, 128_000)
    header(("n", "insert all incl. rehash (ms)", "per insert (us)", "lookup (us)",
            "capacity", "load factor", "collision buckets"), (10, 27, 15, 11, 10, 12, 17))
    master = random.Random(101)
    for n in sizes:
        keys = [f"player-{index}" for index in range(n)]
        lookup_keys = [keys[master.randrange(n)] for _ in range(min(n, 10_000))]

        def insert_all():
            table = HashTable()
            for index, key in enumerate(keys):
                table.put(key, index)
            return table

        t_put, table = timed(insert_all, 1)
        t_get, _ = timed(lambda: [table.get(key) for key in lookup_keys], 3)
        assert table.size() == n and table.get(keys[-1]) == n - 1
        step = max(1, n // 200)
        for index in range(0, n, step):
            assert table.get(keys[index]) == index
        assert table.load_factor() <= 0.75 + 1e-9
        row((n, f"{t_put * 1000:.2f}", f"{micros(t_put, n):.3f}",
             f"{micros(t_get, len(lookup_keys)):.3f}", table.capacity(),
             f"{table.load_factor():.2f}", table.collisions()),
            (10, 27, 15, 11, 10, 12, 17))


def bench_min_heap():
    section("3) MinHeap: n inserts followed by n extract-min")
    sizes = (500, 2_000, 8_000) if QUICK else (1_000, 4_000, 16_000)
    header(("n", "insert all (ms)", "per insert (us)", "extract all (ms)",
            "per extract (us)", "sorted result"), (10, 18, 16, 19, 17, 14))
    rng = random.Random(202)
    for n in sizes:
        data = [rng.randrange(10 ** 9) for _ in range(n)]
        insert_times = []
        extract_times = []
        extracted = None
        for _ in range(3):
            heap = MinHeap()
            started = time.perf_counter()
            for value in data:
                heap.insert(value)
            inserted = time.perf_counter()
            extracted = [heap.extract_min() for _ in range(n)]
            finished = time.perf_counter()
            insert_times.append(inserted - started)
            extract_times.append(finished - inserted)
        assert extracted == sorted(data) and heap.is_empty()
        t_ins, t_ext = min(insert_times), min(extract_times)
        row((n, f"{t_ins * 1000:.2f}", f"{micros(t_ins, n):.3f}",
             f"{t_ext * 1000:.2f}", f"{micros(t_ext, n):.3f}", "OK"),
            (10, 18, 16, 19, 17, 14))


def bench_avl():
    section("4) AVL tree: insert / search / delete with balance validation")
    sizes = (500, 1_000, 2_000, 4_000) if QUICK else (1_000, 2_000, 4_000, 8_000, 16_000)
    header(("n", "insert all (ms)", "per insert (us)", "height", "log2(n+1)", "search (us)",
            "delete n/2 (ms)", "valid"), (10, 16, 16, 7, 10, 11, 16, 6))
    rng = random.Random(303)
    for n in sizes:
        keys = rng.sample(range(n * 10), n)
        probes = [keys[rng.randrange(n)] for _ in range(3_000)]
        tree = AVLTree()
        started = time.perf_counter()
        for key in keys:
            tree.insert(key, key)
        t_ins = time.perf_counter() - started
        height = tree.height()
        t_search, _ = timed(lambda: [tree.search(key) for key in probes], 3)
        assert tree.size() == n and tree.validate()
        started = time.perf_counter()
        for key in keys[::2]:
            tree.delete(key)
        t_del = time.perf_counter() - started
        valid = tree.validate() and tree.size() == n - len(keys[::2])
        assert valid
        row((n, f"{t_ins * 1000:.2f}", f"{micros(t_ins, n):.3f}", height,
             f"{math.log2(n + 1):.1f}", f"{micros(t_search, len(probes)):.3f}",
             f"{t_del * 1000:.2f}", "yes" if valid else "NO"),
            (10, 16, 16, 7, 10, 11, 16, 6))


# ====================================================================== #
# graph algorithms
# ====================================================================== #
def make_grid(rows, cols, seed):
    graph = Graph(rows * cols)
    rng = random.Random(seed)
    for r in range(rows):
        for c in range(cols):
            u = r * cols + c
            if c + 1 < cols:
                graph.add_edge(u, u + 1, rng.randint(1, 9))
            if r + 1 < rows:
                graph.add_edge(u, u + cols, rng.randint(1, 9))
    return graph


def bench_graph_algorithms():
    section("5) Graph algorithms: BFS and Dijkstra (MinHeap) on grid graphs")
    sizes = ((6, 6), (10, 10), (16, 16)) if QUICK else ((10, 10), (20, 20), (40, 40), (60, 60))
    header(("grid", "V", "E", "BFS (ms)", "Dijkstra (ms)", "Dijkstra us/edge",
            "weighted cost", "hops"), (10, 7, 7, 10, 14, 17, 14, 7))
    for rows, cols in sizes:
        graph = make_grid(rows, cols, seed=rows * 100 + cols)
        vertex_count = rows * cols
        target = vertex_count - 1

        def bfs_neighbors(u):
            return [v for v, weight, edge_id in graph.neighbors(u)]

        def dijkstra_neighbors(u):
            return [(v, weight) for v, weight, edge_id in graph.neighbors(u)]

        t_bfs, bfs_result = timed(
            lambda: bfs(vertex_count, [0], bfs_neighbors), 3)
        t_dij, dij_result = timed(
            lambda: dijkstra(vertex_count, [0], dijkstra_neighbors, target), 3)
        dist_bfs, parent_bfs = bfs_result
        dist_dij, parent_dij = dij_result
        assert dist_bfs[target] == rows + cols - 2
        assert parent_dij[target] != -1 and parent_bfs[target] != -1
        # reconstruct one shortest path and check the weighted cost
        cost = 0.0
        node = target
        while node != 0:
            previous = parent_dij[node]
            for v, weight, edge_id in graph.neighbors(previous):
                if v == node:
                    cost += weight
                    break
            node = previous
        assert abs(cost - dist_dij[target]) < 1e-9
        row((f"{rows}x{cols}", vertex_count, graph.edge_count(),
             f"{t_bfs * 1000:.3f}", f"{t_dij * 1000:.3f}",
             f"{micros(t_dij, graph.edge_count()):.3f}", f"{dist_dij[target]:.0f}",
             dist_bfs[target]),
            (10, 7, 7, 10, 14, 17, 14, 7))


def catan_game_for_benchmark(seed=7):
    game = Game(4, seed=seed)
    for index in range(4):
        game.add_player(f"P{index + 1}")
    game.start()
    game.turn_order = [0, 1, 2, 3]
    game.current_index = 0
    game.phase = ACTION
    return game


def bench_catan_board():
    section("6) On the real Catan board: route advisor and longest-road DFS")
    game = catan_game_for_benchmark(seed=7)
    board = game.board
    stats = board_stats(board)
    print(f"board: {stats['tiles']} tiles, {stats['vertices']} vertices, "
          f"{stats['edges']} edges")
    # route advisor: BFS + Dijkstra for every target from the starting vertex
    board.vertices[0].building = {"type": "settlement", "owner": 0}
    for vertex in board.vertices[1:]:
        vertex.building = None
    for edge in board.edges:
        edge.owner = None
    targets = [vid for vid in range(1, len(board.vertices))]
    samples = 20
    started = time.perf_counter()
    for _ in range(samples):
        for target in targets:
            game.suggest_route(0, target)
    t_route = time.perf_counter() - started
    calls = samples * len(targets)
    print(f"suggest_route (BFS + Dijkstra for one target, both algorithms): "
          f"{micros(t_route, calls):.1f} us/call over {calls} calls")

    # longest road: 15 owned roads (the maximum a player can build) arranged
    # as random connected subgraphs of the board; 20 random trials
    game.awards = {"longest_road": None, "largest_army": None}
    rng = random.Random(404)
    trials = 12 if QUICK else 30
    durations = []
    lengths = []
    for _ in range(trials):
        for edge in board.edges:
            edge.owner = None
        frontier = []
        seen_edges = set()
        start_vertex = rng.randrange(len(board.vertices))

        def add_incident(vertex_id):
            for eid in board.vertices[vertex_id].edges:
                if eid not in seen_edges:
                    seen_edges.add(eid)
                    frontier.append(eid)

        add_incident(start_vertex)
        chosen = 0
        while chosen < 15 and frontier:
            index = rng.randrange(len(frontier))
            eid = frontier.pop(index)
            board.edges[eid].owner = 0
            chosen += 1
            edge = board.edges[eid]
            add_incident(edge.a)
            add_incident(edge.b)
        started = time.perf_counter()
        length, path = game.longest_road_for(0)
        durations.append(time.perf_counter() - started)
        lengths.append(length)
        assert len(path) == length
    print(f"longest_road_for: {trials} random 15-edge networks -> "
          f"avg length {sum(lengths) / len(lengths):.1f}, "
          f"avg {sum(durations) / len(durations) * 1000:.2f} ms, "
          f"max {max(durations) * 1000:.2f} ms")
    for edge in board.edges:
        edge.owner = None


# ====================================================================== #
# sorting and searching
# ====================================================================== #
def bench_sorting():
    section("7) MergeSort (stable): random and reverse-sorted inputs")
    sizes = (500, 1_500, 4_000) if QUICK else (1_000, 2_000, 4_000, 8_000, 16_000, 32_000)
    header(("n", "n log2 n", "random (ms)", "us/item", "reverse (ms)", "us/item",
            "verified"), (8, 10, 13, 9, 13, 9, 9))
    rng = random.Random(505)
    for n in sizes:
        data = [rng.randrange(10 ** 9) for _ in range(n)]
        reversed_data = sorted(data, reverse=True)
        t_random, result = timed(lambda: merge_sort(data), 3)
        t_rev, result_rev = timed(lambda: merge_sort(reversed_data), 3)
        expected = sorted(data)
        verified = result == expected and result_rev == expected and result is not data
        assert verified
        bits = n * (n.bit_length())
        row((n, bits, f"{t_random * 1000:.2f}", f"{micros(t_random, n):.3f}",
             f"{t_rev * 1000:.2f}", f"{micros(t_rev, n):.3f}", "OK" if verified else "NO"),
            (8, 10, 13, 9, 13, 9, 9))


def bench_binary_search():
    section("8) Binary search: lower_bound / upper_bound on sorted Python lists")
    sizes = (1_000, 4_000, 16_000) if QUICK else (1_000, 10_000, 100_000, 1_000_000)
    header(("n", "log2 n", "queries", "lower_bound (us/query)", "upper_bound (us/query)",
            "total (ms)", "verified"), (10, 8, 9, 20, 20, 11, 9))
    rng = random.Random(606)
    for n in sizes:
        data = list(range(0, 2 * n, 2))          # sorted, strictly increasing
        queries = 2_000 if QUICK else (5_000 if n >= 100_000 else 20_000)
        targets = [rng.randrange(2 * n + 10) for _ in range(queries)]

        def run_lower():
            return [lower_bound(data, target) for target in targets]

        def run_upper():
            return [upper_bound(data, target) for target in targets]

        t_low, low_result = timed(run_lower, 3)
        t_up, up_result = timed(run_upper, 3)
        import bisect
        verified = (low_result == [bisect.bisect_left(data, x) for x in targets]
                    and up_result == [bisect.bisect_right(data, x) for x in targets])
        assert verified
        row((n, f"{n.bit_length() - 1}", queries, f"{micros(t_low, queries):.3f}",
             f"{micros(t_up, queries):.3f}", f"{(t_low + t_up) * 1000:.2f}",
             "OK" if verified else "NO"),
            (10, 8, 9, 20, 20, 11, 9))


# ====================================================================== #
# persistence / ranking / reports
# ====================================================================== #
def bench_store():
    section("9) Store queries: AVL leaderboard, range filter and merge-sort reports")
    profile_count = 40 if QUICK else 120
    match_count = 100 if QUICK else 400
    with tempfile.TemporaryDirectory(prefix="catan_bench_") as tmp:
        store = DataStore(tmp)
        for index in range(profile_count):
            store.get_or_create_profile(f"Player{index:03d}")
        rng = random.Random(707)
        profile_ids = list(range(1, profile_count + 1))
        store.matches.clear()
        by_pid = {pid: store.find_profile(pid) for pid in profile_ids}
        # register matches without rewriting the JSON files on every call
        original_save = store.save
        store.save = lambda: None
        for number in range(match_count):
            participants = rng.sample(profile_ids, 4)
            points = {pid: rng.randint(1, 10) for pid in participants}
            winner = rng.choice(participants)
            points[winner] = 10
            start = 1_000.0 + number * 10.0
            end = start + rng.uniform(30.0, 600.0)
            result = MatchResult(
                f"bench-{number}", start, end, winner, participants, points,
                trade_count=rng.randint(0, 5), turn_count=rng.randint(10, 100),
                finished=True, names={pid: f"Player{pid - 1:03d}" for pid in participants})
            chosen = {pid: by_pid[pid] for pid in participants}
            store.record_match(result, chosen)
        store.save = original_save
        assert store.matches.size() == match_count

        t_top, top_entries = timed(lambda: store.leaderboard(10), 100)
        assert len(top_entries) == 10 and top_entries[0]["rank"] == 1
        t_filter, filtered = timed(lambda: store.leaderboard(10, min_wins=1, max_wins=3), 100)
        assert all(1 <= entry["profile"]["wins"] <= 3 for entry in filtered)
        t_report, rows = timed(lambda: store.report("duration"), 5)
        assert len(rows) == match_count
        t_range, ranged = timed(lambda: store.report("end", 2_000.0, 3_000.0), 10)
        assert all(2_000.0 <= item["endTime"] <= 3_000.0 for item in ranged)
        print(f"profiles={profile_count}, matches={match_count}, "
              f"ranking height={store.ranking.height()}")
        print(f"leaderboard(k=10):              {micros(t_top, 1):8.2f} us/call")
        print(f"leaderboard(k=10, wins 1..3):   {micros(t_filter, 1):8.2f} us/call "
              f"-> {len(filtered)} entries")
        print(f"report(duration, sort all):     {t_report * 1000:8.2f} ms  "
              f"-> {len(rows)} rows")
        print(f"report(end in [2000,3000]):     {t_range * 1000:8.2f} ms  "
              f"-> {len(ranged)} rows")


# ====================================================================== #
# complexity analysis
# ====================================================================== #
COMPLEXITY_ROWS = [
    ("آرایهٔ پویا (DynamicArray)",
     "دسترسی/درج/حذف در انتها O(1) سرشکن؛ درج/حذف میانه O(n)؛ جستجو O(n)",
     "ظرفیت با ضریب ۲ رشد می‌کند؛ هزینهٔ کل کپی‌ها سری هندسی و سرشکن O(1) است."),
    ("پشته (Stack)",
     "push / pop / peek همگی O(1) سرشکن",
     "روی DynamicArray؛ فقط انتهای آرایه تغییر می‌کند."),
    ("صف حلقوی (CircularQueue)",
     "enqueue / dequeue / peek همگی O(1) سرشکن",
     "شمارنده‌های head/tail و رشد حلقه‌ای بافر."),
    ("لیست پیوندی یک‌طرفه (SinglyLinkedList)",
     "درج در ابتدا O(1)؛ جستجو/حذف O(n)",
     "زنجیرهٔ گره‌ها برای زنجیره‌سازی جدول هش؛ پیمایش خطی است."),
    ("جدول هش (HashTable)",
     "put / get / remove سرشکن O(1)؛ بدترین حالت O(n)؛ بازآرایی O(n) سرشکن",
     "زنجیره‌سازی جداگانه؛ بار جدول ≤ 0.75 نگه داشته می‌شود و ظرفیت ۲ برابر می‌شود."),
    ("صف اولویت (MinHeap)",
     "insert / extract_min هر یک O(log n)؛ peek O(1)",
     "ساخت با n درج متوالی O(n log n)؛ حافظه O(n)."),
    ("درخت متوازن (AVLTree)",
     "search / insert / delete هر یک O(log n)؛ inorder O(n)",
     "top_k و range_query هر یک O(log n + k)؛ count_less از O(log n)؛ ارتفاع ≤ 1.44 log2(n+2)."),
    ("گراف (Graph با لیست مجاورت)",
     "افزودن یال O(1)؛ پیمایش همسایه‌های u برابر O(deg(u))",
     "حافظه O(V + E)؛ مناسب گراف کم‌یال صفحهٔ کاتان (54 رأس، 72 یال)."),
    ("جستجوی سطحی BFS",
     "زمان O(V + E)؛ حافظه O(V)",
     "صف حلقوی به‌عنوان صف؛ چندمنبعی؛ مسیر کوتاه بر حسب تعداد یال."),
    ("الگوریتم دایکسترا (Dijkstra)",
     "زمان O((V + E) log V)؛ حافظه O(V + E)",
     "با MinHeap دست‌ساز و بدون decrease-key (درج دوبارهٔ رکورد به‌روز)؛ وزن‌های مثبت."),
    ("جادهٔ بلندترین (Longest Road DFS)",
     "بدترین حالت نمایی (O(2^E) تا O(E·2^E) روی گراف‌های متراکم)؛ O(E) حافظه",
     "روی گراف کم‌یال و صفحه‌ای کاتان (هر بازیکن حداکثر ۵ جاده؛ آزمون تنش: ۱۵ یال متصل) "
     "در عمل بسیار سریع است؛ آغاز/پایان روی رأس دارای ساختمان حریف مجاز، عبور از آن ممنوع."),
    ("مرتب‌سازی ادغامی (MergeSort)",
     "O(n log n) در همهٔ حالات (بهترین/میانگین/بدترین)؛ حافظهٔ کمکی O(n)",
     "پایدار؛ نسخهٔ نزولی نیز با مقایسهٔ معکوس پایدار پیاده‌سازی شده است."),
    ("جستجوی دودویی (lower/upper bound)",
     "O(log n) زمان؛ O(1) حافظه",
     "روی نسخهٔ مرتب‌شده با MergeSort؛ مرزهای بازه را شامل (inclusive) برمی‌گرداند."),
    ("گزارش‌ها و جدول رتبه‌بندی",
     "گزارش: O(m log m) مرتب‌سازی + O(log m + k) بازه؛ رتبه‌بندی: O(log n + k) / O(log n)",
     "گزارش روی رونوشت ماتریس مسابقات؛ leaderboard با پیمایش میان‌ترتیب AVL و range_query."),
]


def print_complexity():
    section("10) تحلیل پیچیدگی / Complexity Analysis")
    print("ساختار یا الگوریتم | پیچیدگی زمانی و حافظه | توضیح")
    print("-" * 78)
    for name, complexity, note in COMPLEXITY_ROWS:
        print(f"* {name}")
        print(f"    زمان/حافظه: {complexity}")
        print(f"    توضیح: {note}")
    print("-" * 78)
    print("نمادها: n اندازهٔ ورودی، V تعداد رأس‌ها، E تعداد یال‌ها، k اندازهٔ خروجی،")
    print("m تعداد مسابقات ثبت‌شده. «سرشکن» یعنی amortized.")


def main(argv=None):
    global QUICK
    parser = argparse.ArgumentParser(description="Benchmark the hand-written DS/algorithms")
    parser.add_argument("--quick", action="store_true", help="smaller input sizes")
    args = parser.parse_args(argv)
    QUICK = args.quick
    print("Catan Python project - benchmark")
    print(f"Python {sys.version.split()[0]} on {sys.platform}; quick={QUICK}")
    bench_linear()
    bench_hash_table()
    bench_min_heap()
    bench_avl()
    bench_graph_algorithms()
    bench_catan_board()
    bench_sorting()
    bench_binary_search()
    bench_store()
    print_complexity()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
