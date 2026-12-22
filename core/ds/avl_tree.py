"""Self balancing AVL search tree used for the persistent ranking table.

Keys are tuples ordered ascending; for the leaderboard we store
``(-wins, -total_points, profile_id)`` so that an in-order traversal yields the
best players first and a ``top_k`` / ``range`` query is cheap.
"""


class _AVLNode:
    __slots__ = ("key", "value", "left", "right", "height", "size")

    def __init__(self, key, value):
        self.key = key
        self.value = value
        self.left = None
        self.right = None
        self.height = 1
        self.size = 1


class AVLTree:
    __slots__ = ("_root", "_count")

    def __init__(self):
        self._root = None
        self._count = 0

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _h(node) -> int:
        return node.height if node is not None else 0

    @staticmethod
    def _sz(node) -> int:
        return node.size if node is not None else 0

    def _update(self, node) -> None:
        node.height = 1 + max(self._h(node.left), self._h(node.right))
        node.size = 1 + self._sz(node.left) + self._sz(node.right)

    def _balance_factor(self, node) -> int:
        return self._h(node.left) - self._h(node.right)

    def _rotate_right(self, y):
        x = y.left
        t2 = x.right
        x.right = y
        y.left = t2
        self._update(y)
        self._update(x)
        return x

    def _rotate_left(self, x):
        y = x.right
        t2 = y.left
        y.left = x
        x.right = t2
        self._update(x)
        self._update(y)
        return y

    def _rebalance(self, node):
        self._update(node)
        bf = self._balance_factor(node)
        if bf > 1:
            if self._balance_factor(node.left) < 0:
                node.left = self._rotate_left(node.left)
            return self._rotate_right(node)
        if bf < -1:
            if self._balance_factor(node.right) > 0:
                node.right = self._rotate_right(node.right)
            return self._rotate_left(node)
        return node

    # ------------------------------------------------------------------ #
    # public API
    # ------------------------------------------------------------------ #
    def size(self) -> int:
        return self._count

    def height(self) -> int:
        return self._h(self._root)

    def is_empty(self) -> bool:
        return self._root is None

    def insert(self, key, value=None) -> bool:
        """Returns False when the key already existed (value replaced)."""
        existed = [False]

        def _insert(node, key, value):
            if node is None:
                return _AVLNode(key, value)
            if key < node.key:
                node.left = _insert(node.left, key, value)
            elif key > node.key:
                node.right = _insert(node.right, key, value)
            else:
                node.value = value
                existed[0] = True
                return node
            return self._rebalance(node)

        self._root = _insert(self._root, key, value)
        if not existed[0]:
            self._count += 1
        return not existed[0]

    def delete(self, key) -> bool:
        deleted = [False]

        def _delete(node, key):
            if node is None:
                return None
            if key < node.key:
                node.left = _delete(node.left, key)
            elif key > node.key:
                node.right = _delete(node.right, key)
            else:
                deleted[0] = True
                if node.left is None:
                    return node.right
                if node.right is None:
                    return node.left
                successor = node.right
                while successor.left is not None:
                    successor = successor.left
                node.key, node.value = successor.key, successor.value
                node.right = _delete(node.right, successor.key)
                deleted[0] = True
            return self._rebalance(node)

        self._root = _delete(self._root, key)
        if deleted[0]:
            self._count -= 1
        return deleted[0]

    def search(self, key):
        node = self._root
        while node is not None:
            if key < node.key:
                node = node.left
            elif key > node.key:
                node = node.right
            else:
                return node.value
        return None

    def contains(self, key) -> bool:
        node = self._root
        while node is not None:
            if key < node.key:
                node = node.left
            elif key > node.key:
                node = node.right
            else:
                return True
        return False

    def min_key(self):
        node = self._root
        if node is None:
            return None
        while node.left is not None:
            node = node.left
        return node.key

    def max_key(self):
        node = self._root
        if node is None:
            return None
        while node.right is not None:
            node = node.right
        return node.key

    def count_less(self, key) -> int:
        """Number of stored keys strictly smaller than ``key`` (O(log n))."""
        count = 0
        node = self._root
        while node is not None:
            if key <= node.key:
                node = node.left
            else:
                count += 1 + self._sz(node.left)
                node = node.right
        return count

    def in_order(self) -> list:
        out = []

        def walk(node):
            if node is None:
                return
            walk(node.left)
            out.append((node.key, node.value))
            walk(node.right)

        walk(self._root)
        return out

    def items(self):
        stack = []
        node = self._root
        while stack or node is not None:
            while node is not None:
                stack.append(node)
                node = node.left
            node = stack.pop()
            yield node.key, node.value
            node = node.right

    def top_k(self, k: int) -> list:
        """First k entries in key order (smallest keys)."""
        out = []
        if k <= 0:
            return out
        stack = []
        node = self._root
        while (stack or node is not None) and len(out) < k:
            while node is not None:
                stack.append(node)
                node = node.left
            node = stack.pop()
            out.append((node.key, node.value))
            node = node.right
        return out

    def range_query(self, low, high) -> list:
        """All entries with low <= key <= high, in order."""
        out = []

        def walk(node):
            if node is None:
                return
            if node.key > low:
                walk(node.left)
            if low <= node.key <= high:
                out.append((node.key, node.value))
            if node.key < high:
                walk(node.right)

        walk(self._root)
        return out

    def clear(self) -> None:
        self._root = None
        self._count = 0

    def validate(self) -> bool:
        """Self check used by the unit tests: BST order + AVL balance."""
        def walk(node, low, high):
            if node is None:
                return 0
            if low is not None and node.key <= low:
                return -1
            if high is not None and node.key >= high:
                return -1
            left_h = walk(node.left, low, node.key)
            if left_h < 0:
                return -1
            right_h = walk(node.right, node.key, high)
            if right_h < 0:
                return -1
            if abs(left_h - right_h) > 1:
                return -1
            if node.height != 1 + max(left_h, right_h):
                return -1
            if node.size != 1 + self._sz(node.left) + self._sz(node.right):
                return -1
            return node.height

        return walk(self._root, None, None) >= 0

    def __len__(self):
        return self._count

    def __repr__(self):
        return f"AVLTree(size={self._count}, height={self.height()})"
