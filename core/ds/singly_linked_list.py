"""Singly linked list used for separate chaining inside the hash table."""


class _Node:
    __slots__ = ("key", "value", "next")

    def __init__(self, key, value):
        self.key = key
        self.value = value
        self.next = None


class SinglyLinkedList:
    __slots__ = ("_head", "_size")

    def __init__(self):
        self._head = None
        self._size = 0

    # ------------------------------------------------------------------ #
    def size(self) -> int:
        return self._size

    def is_empty(self) -> bool:
        return self._head is None

    def prepend(self, key, value) -> None:
        node = _Node(key, value)
        node.next = self._head
        self._head = node
        self._size += 1

    def find(self, key):
        node = self._head
        while node is not None:
            if node.key == key:
                return node
            node = node.next
        return None

    def get(self, key, default=None):
        node = self.find(key)
        return default if node is None else node.value

    def remove(self, key) -> bool:
        prev = None
        node = self._head
        while node is not None:
            if node.key == key:
                if prev is None:
                    self._head = node.next
                else:
                    prev.next = node.next
                self._size -= 1
                return True
            prev = node
            node = node.next
        return False

    def items(self):
        node = self._head
        while node is not None:
            yield node.key, node.value
            node = node.next

    def clear(self) -> None:
        self._head = None
        self._size = 0

    def __iter__(self):
        node = self._head
        while node is not None:
            yield node.key, node.value
            node = node.next

    def __len__(self):
        return self._size

    def __repr__(self):
        return f"SinglyLinkedList({list(self.items())!r})"
