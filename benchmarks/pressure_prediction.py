"""Single-branch LRU diagnostic for the A B C A D B experiment only."""
from math import ceil


def retained_prefix(length, page, capacity, chunk):
    # A,B,C have finished. D reserves its one-token generation budget.
    # B is the oldest branch. Evict its short leaf, then whole chunk edges.
    assert capacity % page == chunk % page == 0
    complete = length // page * page
    required = ceil((length + 1) / page) * page
    deficit = 3 * complete + required - capacity
    assert 0 < deficit <= complete
    return (complete - deficit) // chunk * chunk


if __name__ == "__main__":
    for chunk in (4096, 8192, 36032):
        print(chunk, retained_prefix(36001, 64, 131072, chunk))
