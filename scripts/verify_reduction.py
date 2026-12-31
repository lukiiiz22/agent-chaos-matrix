"""Independently cross-check the reducer against every subset of the appointment fixture.

The assertion uses the supervisor's ordered write ledger directly. No counter or verdict
from the reducer decides which runs should count as duplicate bookings.
"""

import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path

from agent_chaos_matrix import Suite, evaluate
from agent_chaos_matrix._isolation import Workers, launch, program_for
from agent_chaos_matrix.experiment import ENTRY
from agent_chaos_matrix.service import Service

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "dispatch"


def main():
    suite = Suite.load(EXAMPLE / "suite.json")
    case = suite.scenarios[0]
    original, candidate = [EXAMPLE / f"{name}.py" for name in ("baseline", "candidate")]
    seed = tuple(f.id for f in case.faults)
    if len(seed) != 7:
        raise RuntimeError("This audit is scoped to the seven-site appointment fixture")

    reduction = evaluate(
        suite, candidate, baseline=original, scenario=case.id, faults=seed, reduce=True
    )
    if not reduction.ok or not reduction.reduction:
        raise RuntimeError(reduction.summary())
    pair = set(reduction.reduction["reduced"])
    if pair != {"old-policy", "lost-reply"}:
        raise RuntimeError("Unexpected reduction")

    subsets = [group for n in range(len(seed) + 1) for group in combinations(case.faults, n)]
    revisions = [program_for(path, sys.executable) for path in (original, candidate)]
    expected = case.expect.writes
    duplicated = [expected[0], *expected]
    with tempfile.TemporaryDirectory(prefix="appointment-audit-") as folder:
        root = Path(folder)
        workers = Workers(root / "bytecode")

        def audit(indexed):
            index, plan = indexed
            selected = {f.id for f in plan}
            outcomes = []
            for revision, program in enumerate(revisions):
                service = Service(case, plan)
                launch(ENTRY, "matrix", program, root / f"{index}-{revision}", service, 60, workers)
                if service.error or not service.completed or service.result != "scheduled":
                    raise RuntimeError(f"Unexpected completion at subset {index}")
                if selected != {e.fault for e in service.events if e.fault}:
                    raise RuntimeError(f"Unexercised fault at subset {index}")
                actual = service.effects
                if actual not in (expected, duplicated):
                    raise RuntimeError(f"Unexpected writes at subset {index}")
                duplicate = actual == duplicated
                if duplicate != (revision == 0 and pair <= selected):
                    raise RuntimeError(f"Counterexample to the reduction at subset {index}")
                outcomes.append(duplicate)
            return tuple(outcomes)

        with ThreadPoolExecutor(max_workers=2) as pool:
            counts = Counter(pool.map(audit, enumerate(subsets)))

    print(
        f"Reduction tested {reduction.reduction['checks']} sets. Exhaustive audit tested {len(subsets)}."
    )
    print(f"Original duplicated, candidate correct: {counts[True, False]}")
    print(f"Both correct: {counts[False, False]}")


if __name__ == "__main__":
    main()
