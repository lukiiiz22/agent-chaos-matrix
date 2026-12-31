"""Delta debugging for a specific observed symptom, with explicit unknown outcomes."""

from __future__ import annotations

from collections.abc import Callable
from itertools import combinations, pairwise

FaultSet = tuple[str, ...]


def minimize(seed: FaultSet, reproduces: Callable[[FaultSet], bool | None]) -> tuple[FaultSet, str]:
    """Reduce a known failure. None means an unexercised or inconclusive test.

    The predicate is expected to memoize physical experiments. For small final
    sets we can check the entire proper power set, even for nonmonotone faults.
    """
    if not seed or len(set(seed)) != len(seed):
        raise ValueError("The seed needs distinct faults")
    current = seed
    divisions = 2
    while len(current) > 1:
        size = len(current)
        stops = [i * size // divisions for i in range(divisions + 1)]
        parts = [current[a:b] for a, b in pairwise(stops)]
        complements = [tuple(f for f in current if f not in p) for p in parts]
        for probe in dict.fromkeys(parts + complements):
            if reproduces(probe) is True:
                current = probe
                divisions = min(len(current), max(2, divisions - 1))
                break
        else:
            if divisions == size:
                break
            divisions = min(size, 2 * divisions)
    while True:
        sizes = range(len(current)) if len(current) <= 4 else [len(current) - 1]
        unknown = False
        for smaller in (s for k in sizes for s in combinations(current, k)):
            result = reproduces(smaller)
            if result is True:
                if not smaller:
                    raise ValueError("The control reproduces the symptom")
                current = smaller
                break
            unknown |= result is None
        else:
            if unknown:
                return current, "unresolved"
            return current, "all-subsets" if len(current) <= 4 else "one-removal"
