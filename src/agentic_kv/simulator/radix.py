"""Compressed radix edges carry tuples of whole Token pages."""
from dataclasses import dataclass, field
from itertools import count


@dataclass(eq=False)
class Node:
    uid: int
    edge: tuple
    parent: "Node | None"
    touched: int = 0
    refs: int = 0
    children: dict = field(default_factory=dict)

    def adjust(self, delta):
        node = self
        while node.parent is not None:
            node.refs += delta
            assert node.refs >= 0
            node = node.parent


class Radix:
    def __init__(self):
        self.root = Node(0, (), None)
        self.nodes = set()
        self.ids = count(1)
        self.ticks = count(1)

    def attach(self, parent, edge, tick):
        node = Node(next(self.ids), edge, parent, tick)
        self.nodes.add(node)
        parent.children[edge[0]] = node
        return node

    def match(self, pages, *, touch=True):
        """Touching lookups materialize a lockable endpoint at a partial edge."""
        node, pos = self.root, 0
        tick = next(self.ticks) if touch else None
        while pos < len(pages):
            child = node.children.get(pages[pos])
            if child is None:
                break
            length = 1
            while (length < len(child.edge) and pos + length < len(pages)
                   and child.edge[length] == pages[pos + length]):
                length += 1
            pos += length
            if touch:
                child.touched = tick
            if length < len(child.edge):
                if touch:
                    node = self.attach(node, child.edge[:length], tick)
                    # Existing leases end at child or below it. Their unlock
                    # walks the updated parent chain, including this new node.
                    node.refs = child.refs
                    child.edge = child.edge[length:]
                    node.children[child.edge[0]] = child
                    child.parent = node
                break
            node = child
        return pos, node

    def insert(self, pages):
        pos, node = self.match(pages)
        if pos < len(pages):
            self.attach(node, pages[pos:], next(self.ticks))
        return len(pages) - pos

    def evict(self, required):
        removed = []
        while required > 0:
            leaf = min((n for n in self.nodes if not n.children and not n.refs),
                       key=lambda n: (n.touched, n.uid))
            del leaf.parent.children[leaf.edge[0]]
            self.nodes.remove(leaf)
            removed.append(dict(node=leaf.uid, pages=len(leaf.edge)))
            required -= len(leaf.edge)
        return removed
