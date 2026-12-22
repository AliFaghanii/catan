"""Unit tests for the hand written data structures."""

import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.ds import (  # noqa: E402
    AVLTree,
    CircularQueue,
    DynamicArray,
    Graph,
    HashTable,
    MinHeap,
    SinglyLinkedList,
    Stack,
    hash_key,
)


class DynamicArrayTests(unittest.TestCase):
    def test_append_get_set_and_growth(self):
        array = DynamicArray(2)
        self.assertEqual(array.size(), 0)
        initial_capacity = array.capacity()
        for value in range(100):
            array.append(value)
        self.assertEqual(array.size(), 100)
        self.assertGreaterEqual(array.capacity(), 100)
        self.assertGreater(array.capacity(), initial_capacity)
        for index in range(100):
            self.assertEqual(array.get(index), index)
        array.set(50, -5)
        self.assertEqual(array[50], -5)
        self.assertEqual(array[-1], 99)
        self.assertEqual(array.to_list()[:3], [0, 1, 2])

    def test_insert_remove_pop_and_shrink(self):
        array = DynamicArray(8)
        for value in range(20):
            array.append(value)
        array.insert(0, "first")
        array.insert(5, "mid")
        array.insert(array.size(), "last")
        self.assertEqual(array.get(0), "first")
        self.assertEqual(array.get(5), "mid")
        self.assertEqual(array.get(array.size() - 1), "last")
        self.assertEqual(array.index_of("mid"), 5)
        self.assertEqual(array.index_of("missing"), -1)
        self.assertEqual(array.remove_at(0), "first")
        self.assertEqual(array.remove_at(4), "mid")
        self.assertEqual(array.pop(), "last")
        capacity_before = array.capacity()
        while array.size() > 2:
            array.pop()
        self.assertLess(array.capacity(), capacity_before)
        self.assertEqual(array.to_list(), [0, 1])

    def test_out_of_range_raises(self):
        array = DynamicArray()
        with self.assertRaises(IndexError):
            array.get(0)
        with self.assertRaises(IndexError):
            array.pop()
        with self.assertRaises(IndexError):
            array.insert(5, 1)
        array.append(10)
        with self.assertRaises(IndexError):
            array.set(1, 2)

    def test_clear_and_iteration(self):
        array = DynamicArray()
        for value in range(10):
            array.append(value)
        self.assertEqual([v for v in array], list(range(10)))
        self.assertEqual(len(array), 10)
        array.clear()
        self.assertTrue(array.is_empty())
        self.assertEqual(array.to_list(), [])


class StackTests(unittest.TestCase):
    def test_lifo_and_overflow(self):
        stack = Stack(3)
        self.assertTrue(stack.is_empty())
        stack.push("a")
        stack.push("b")
        stack.push("c")
        self.assertTrue(stack.is_full())
        self.assertEqual(stack.peek(), "c")
        self.assertEqual(stack.to_list(), ["a", "b", "c"])
        self.assertEqual(stack.pop(), "c")
        self.assertEqual(stack.pop(), "b")
        self.assertEqual(stack.size(), 1)
        stack.push("d")
        self.assertEqual(stack.pop(), "d")
        self.assertEqual(stack.pop(), "a")
        self.assertTrue(stack.is_empty())
        with self.assertRaises(IndexError):
            stack.pop()
        with self.assertRaises(IndexError):
            stack.peek()
        for value in range(3):
            stack.push(value)
        with self.assertRaises(OverflowError):
            stack.push(99)
        stack.clear()
        self.assertTrue(stack.is_empty())


class CircularQueueTests(unittest.TestCase):
    def test_wraparound_and_resize(self):
        queue = CircularQueue(4)
        for value in range(4):
            queue.enqueue(value)
        self.assertTrue(queue.is_full())
        self.assertEqual(queue.dequeue(), 0)
        self.assertEqual(queue.dequeue(), 1)
        queue.enqueue(4)
        queue.enqueue(5)
        self.assertEqual(queue.to_list(), [2, 3, 4, 5])
        # force growth: capacity 4 is full now, enqueue triggers resize
        queue.enqueue(6)
        self.assertEqual(queue.to_list(), [2, 3, 4, 5, 6])
        self.assertEqual(queue.capacity(), 8)
        self.assertEqual(queue.peek(), 2)
        drained = []
        while not queue.is_empty():
            drained.append(queue.dequeue())
        self.assertEqual(drained, [2, 3, 4, 5, 6])
        with self.assertRaises(IndexError):
            queue.dequeue()
        with self.assertRaises(IndexError):
            queue.peek()

    def test_random_vs_reference(self):
        rng = random.Random(4)
        queue = CircularQueue(2)
        reference = []
        for _ in range(2000):
            if rng.random() < 0.6:
                value = rng.randrange(1000)
                queue.enqueue(value)
                reference.append(value)
            elif reference:
                self.assertEqual(queue.dequeue(), reference.pop(0))
            self.assertEqual(queue.size(), len(reference))
        self.assertEqual(queue.to_list(), reference)


class SinglyLinkedListTests(unittest.TestCase):
    def test_prepend_find_remove(self):
        linked = SinglyLinkedList()
        self.assertTrue(linked.is_empty())
        for key in ("a", "b", "c"):
            linked.prepend(key, key.upper())
        self.assertEqual(linked.size(), 3)
        self.assertEqual(linked.to_list() if hasattr(linked, "to_list") else
                         [k for k, _ in linked], ["c", "b", "a"])
        self.assertEqual(linked.get("b"), "B")
        self.assertEqual(linked.get("zzz", "default"), "default")
        self.assertTrue(linked.find("a") is not None)
        self.assertTrue(linked.remove("b"))
        self.assertFalse(linked.remove("b"))
        self.assertEqual(linked.size(), 2)
        self.assertEqual([item for item in linked], [("c", "C"), ("a", "A")])
        linked.prepend("d", "D")
        linked.remove("d")
        linked.remove("c")
        linked.remove("a")
        self.assertTrue(linked.is_empty())


class HashTableTests(unittest.TestCase):
    def test_hash_key_is_deterministic(self):
        self.assertEqual(hash_key("abc"), hash_key("abc"))
        self.assertEqual(hash_key((1, 2)), hash_key((1, 2)))
        self.assertNotEqual(hash_key((1, 2)), hash_key((2, 1)))

    def test_put_get_update_remove(self):
        table = HashTable(8)
        self.assertTrue(table.put("name", "Ali"))
        self.assertFalse(table.put("name", "Reza"))
        self.assertEqual(table.size(), 1)
        self.assertEqual(table.get("name"), "Reza")
        self.assertEqual(table["name"], "Reza")
        self.assertTrue(table.contains("name"))
        table["age"] = 20
        self.assertEqual(table.require("age"), 20)
        self.assertEqual(sorted(table.keys()), ["age", "name"])
        self.assertEqual(sorted(table.values(), key=str), [20, "Reza"])
        self.assertTrue(table.remove("name"))
        self.assertFalse(table.remove("name"))
        self.assertIsNone(table.get("name"))
        with self.assertRaises(KeyError):
            table.require("name")
        with self.assertRaises(KeyError):
            del table["missing"]

    def test_separate_chaining_collisions(self):
        table = HashTable(8)
        # 1 and 9 both map to bucket 1 with capacity 8
        for key in (1, 9, 17, 25):
            table.put(key, f"v{key}")
        self.assertEqual(table.size(), 4)
        self.assertGreaterEqual(table.collisions(), 1)
        for key in (1, 9, 17, 25):
            self.assertEqual(table.get(key), f"v{key}")
        self.assertTrue(table.remove(9))
        self.assertEqual(table.size(), 3)
        self.assertEqual(table.get(17), "v17")
        self.assertEqual(table.get(1), "v1")

    def test_rehash_keeps_all_entries(self):
        rng = random.Random(7)
        table = HashTable(4)
        expected = {}
        keys = [f"k{rng.randrange(10 ** 9)}" for _ in range(40)] + list(range(60))
        for index, key in enumerate(keys):
            value = index * 3
            new_key = table.put(key, value)
            self.assertEqual(new_key, key not in expected)
            expected[key] = value
        self.assertEqual(table.size(), len(expected))
        self.assertGreater(table.capacity(), 16)
        self.assertLessEqual(table.load_factor(), 0.75 + 1e-9)
        for key, value in expected.items():
            self.assertEqual(table.get(key), value)
        removed = 0
        for key in keys:
            if table.remove(key):
                removed += 1
                del expected[key]
        self.assertEqual(removed, len(keys))
        self.assertEqual(table.size(), len(expected))
        for key, value in expected.items():
            self.assertEqual(table.get(key), value)
        table.clear()
        self.assertEqual(table.size(), 0)

    def test_tuple_keys_and_len(self):
        table = HashTable()
        table.put((0, 1), "north")
        table.put((0, -1), "south")
        self.assertEqual(table.get((0, 1)), "north")
        self.assertEqual(table.get((0, -1)), "south")
        self.assertEqual(len(table), 2)


class MinHeapTests(unittest.TestCase):
    def test_extract_min_sorted(self):
        heap = MinHeap()
        values = [5, 3, 8, 1, 9, 2, 7, 4, 6, 0]
        for value in values:
            heap.insert(value)
        self.assertEqual(heap.size(), len(values))
        self.assertEqual(heap.peek(), 0)
        extracted = [heap.extract_min() for _ in range(len(values))]
        self.assertEqual(extracted, sorted(values))
        self.assertTrue(heap.is_empty())
        with self.assertRaises(IndexError):
            heap.extract_min()
        with self.assertRaises(IndexError):
            heap.peek()

    def test_random_and_tuples(self):
        rng = random.Random(11)
        heap = MinHeap()
        values = [rng.randrange(1000) for _ in range(500)]
        for value in values:
            heap.insert((value, rng.random()))
        # insert more after a few extractions
        for _ in range(50):
            heap.extract_min()
        extra = [rng.randrange(1000) for _ in range(100)]
        for value in extra:
            heap.insert((value, 0.5))
        out = []
        while not heap.is_empty():
            out.append(heap.extract_min())
        self.assertEqual(len(out), len(values) - 50 + len(extra))
        self.assertEqual([o[0] for o in out], sorted([o[0] for o in out]))
        self.assertEqual(heap.size(), 0)


class GraphTests(unittest.TestCase):
    def test_vertices_and_edges(self):
        graph = Graph(5)
        self.assertEqual(graph.vertex_count(), 5)
        self.assertEqual(graph.edge_count(), 0)
        graph.add_edge(0, 1, 2, edge_id=0)
        graph.add_edge(1, 2, 3, edge_id=1)
        graph.add_edge(0, 2, 1, edge_id=2)
        self.assertEqual(graph.edge_count(), 3)
        self.assertEqual(graph.degree(0), 2)
        self.assertEqual(graph.degree(1), 2)
        self.assertEqual(graph.degree(2), 2)
        self.assertEqual(graph.degree(3), 0)
        neighbours = {v: (w, eid) for v, w, eid in graph.neighbors(1)}
        self.assertEqual(neighbours, {0: (2, 0), 2: (3, 1)})
        new_id = graph.add_vertex()
        self.assertEqual(new_id, 5)
        self.assertEqual(graph.vertex_count(), 6)
        graph.clear()
        self.assertEqual(graph.vertex_count(), 0)
        self.assertEqual(graph.edge_count(), 0)


class AVLTreeTests(unittest.TestCase):
    def test_insert_search_and_order(self):
        tree = AVLTree()
        self.assertTrue(tree.is_empty())
        keys = [5, 3, 8, 1, 4, 7, 9, 2, 6]
        for key in keys:
            self.assertTrue(tree.insert(key, f"v{key}"))
        self.assertFalse(tree.insert(5, "updated"))
        self.assertEqual(tree.size(), len(keys))
        self.assertEqual(tree.search(5), "updated")
        self.assertIsNone(tree.search(100))
        self.assertTrue(tree.contains(9))
        self.assertEqual(tree.min_key(), 1)
        self.assertEqual(tree.max_key(), 9)
        self.assertTrue(tree.validate())
        self.assertEqual([k for k, _ in tree.in_order()], sorted(keys))
        self.assertEqual([k for k, _ in tree.top_k(3)], [1, 2, 3])
        self.assertEqual(tree.top_k(0), [])
        self.assertEqual([k for k, _ in tree.range_query(3, 6)], [3, 4, 5, 6])
        self.assertEqual(tree.range_query(10, 20), [])
        self.assertTrue(tree.delete(5))
        self.assertFalse(tree.delete(5))
        self.assertTrue(tree.validate())
        self.assertEqual(tree.size(), len(keys) - 1)
        self.assertNotIn(5, [k for k, _ in tree.in_order()])

    def test_height_stays_logarithmic(self):
        tree = AVLTree()
        for key in range(1, 1024):  # sorted input would make a plain BST a chain
            tree.insert(key, key)
        self.assertTrue(tree.validate())
        self.assertLessEqual(tree.height(), 20)  # 1.44 * log2(1025) ≈ 14.4 + 1
        tree.clear()
        self.assertEqual(tree.size(), 0)
        self.assertTrue(tree.validate())

    def test_random_insert_delete_matches_sorted_reference(self):
        rng = random.Random(99)
        tree = AVLTree()
        reference = {}
        for step in range(1500):
            key = rng.randrange(300)
            if rng.random() < 0.65:
                existed = key in reference
                self.assertEqual(tree.insert(key, step), not existed)
                reference[key] = step
            else:
                expected = key in reference
                self.assertEqual(tree.delete(key), expected)
                reference.pop(key, None)
            if step % 50 == 0:
                self.assertTrue(tree.validate())
                self.assertEqual(tree.size(), len(reference))
        self.assertTrue(tree.validate())
        self.assertEqual(tree.in_order(), sorted(reference.items()))
        sample = rng.sample(sorted(reference), min(10, len(reference)))
        for low in sample:
            high = low + rng.randrange(1, 40)
            expected = [(k, reference[k]) for k in sorted(reference) if low <= k <= high]
            self.assertEqual(tree.range_query(low, high), expected)
        self.assertEqual(tree.top_k(7), sorted(reference.items())[:7])


if __name__ == "__main__":
    unittest.main()
