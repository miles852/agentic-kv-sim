"""Optional standalone CPU smoke test for SGLang v0.5.9."""
from sglang.srt.mem_cache.radix_cache import (
    EvictParams, InsertParams, MatchPrefixParams, RadixCache, RadixKey,
)
import torch


class Allocator:
    device = torch.device("cpu")

    def __init__(self):
        self.freed = []

    def free(self, values):
        self.freed.extend(values.tolist())


def main():
    allocator = Allocator()
    tree = RadixCache.create_simulated(page_size=4, mock_allocator=allocator)
    tree.insert(InsertParams(key=RadixKey(list(range(8))), value=torch.arange(8)))
    hit = tree.match_prefix(MatchPrefixParams(key=RadixKey([0, 1, 2, 3, 9, 9, 9, 9])))
    assert hit.device_indices.tolist() == list(range(4))
    tree.inc_lock_ref(hit.last_device_node)
    tree.evict(EvictParams(num_tokens=8))
    assert allocator.freed == [4, 5, 6, 7]
    tree.dec_lock_ref(hit.last_device_node)
    tree.evict(EvictParams(num_tokens=4))
    assert allocator.freed == [4, 5, 6, 7, 0, 1, 2, 3]
    print("CPU radix probe passed")


if __name__ == "__main__":
    main()
