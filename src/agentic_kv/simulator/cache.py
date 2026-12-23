from contextlib import contextmanager
from dataclasses import dataclass

from .radix import Radix


@dataclass(frozen=True)
class Config:
    page_size: int
    capacity_tokens: int
    lookup_rule: str = "recompute_last"
    policy: str = "lru"
    writeback: str = "prompt_only"

    def __post_init__(self):
        if any(type(x) is not int or x <= 0 for x in (self.page_size, self.capacity_tokens)):
            raise ValueError("page_size and capacity_tokens must be positive integers")
        if self.capacity_tokens % self.page_size:
            raise ValueError("capacity_tokens must be page aligned")
        if self.policy != "lru" or self.writeback != "prompt_only":
            raise ValueError("only lru and prompt_only supported")
        if self.lookup_rule not in ("recompute_last", "full_prefix"):
            raise ValueError("unknown lookup_rule")


class Cache:
    def __init__(self, config):
        self.config = config
        self.limit = config.capacity_tokens // config.page_size
        self.tree = Radix()
        self.private = self.resident = self.peak = 0
        self.evictions = []

    @property
    def locked(self):
        return sum(len(n.edge) for n in self.tree.nodes if n.refs)

    @property
    def used(self):
        return self.private + self.resident

    def check(self):
        assert self.resident == sum(len(n.edge) for n in self.tree.nodes)
        assert self.private >= 0 and self.used <= self.limit
        assert all(n.refs >= 0 for n in self.tree.nodes)
        self.peak = max(self.peak, self.used)

    @contextmanager
    def request(self, req, stats):
        size = self.config.page_size
        ids = req.input_ids
        n = len(ids)
        needed = (n + req.output_tokens + size - 1) // size
        if needed > self.limit:
            raise ValueError(f"{req.key} requires {needed} pages, capacity {self.limit}")
        pages = tuple(ids[i:i+size] for i in range(0, n - size + 1, size))
        raw, _ = self.tree.match(pages, touch=False)
        upper = max(0, n - int(self.config.lookup_rule == "recompute_last"))
        hits, endpoint = self.tree.match(pages[:upper // size])
        endpoint.adjust(1)
        held = 0
        try:
            reserve = needed - hits
            stats.update(raw_matched_tokens=raw * size, missed_tokens=n - hits * size,
                         locked_pages=self.locked, reserved_pages=0, evicted_pages=0)
            deficit = self.used + reserve - self.limit
            if deficit > self.resident - self.locked:
                raise RuntimeError(f"capacity_blocked: need {reserve} private pages")
            if deficit > 0:
                leaves = self.tree.evict(deficit)
                freed = sum(x["pages"] for x in leaves)
                self.resident -= freed
                self.evictions.append(dict(request=req.key, requested_pages=deficit,
                                           freed_pages=freed, leaves=leaves))
                stats["evicted_pages"] = freed
            held = reserve
            self.private += held
            stats.update(reserved_pages=held, active_pages=self.used)
            self.check()
            yield hits * size
            # Re-match at completion: a concurrent request may have published
            # a longer prefix while this lease was in flight.
            added = self.tree.insert(pages)
            assert added <= held
            self.resident += added
            stats["published_pages"] = added
        finally:
            self.private -= held
            endpoint.adjust(-1)
            self.check()
            stats.update(end_pages=self.used, end_resident_pages=self.resident,
                         end_locked_pages=self.locked)
