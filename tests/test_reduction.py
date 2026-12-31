from itertools import combinations
from pathlib import Path

from agent_chaos_matrix import Suite, evaluate
from agent_chaos_matrix.reduction import minimize

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "dispatch"


def test_every_hidden_subset_of_a_six_fault_problem():
    seed = tuple("abcdef")
    for size in range(1, 7):
        for group in combinations(seed, size):
            necessary = set(group)
            reduced, proof = minimize(seed, lambda ids, required=necessary: required <= set(ids))
            assert reduced == group
            assert proof == ("all-subsets" if size <= 4 else "one-removal")


def test_unknown_subsets_cannot_prove_minimality():
    minimal, proof = minimize(
        ("first", "second"), lambda ids: None if ids == ("second",) else len(ids) == 2
    )
    assert minimal == ("first", "second")
    assert proof == "unresolved"


def test_small_nonmonotone_failure_requires_all_subset_checks():
    def reproduces(ids):
        return ids in (("a", "c"), ("a", "b", "c", "d"))

    minimal, proof = minimize(tuple("abcd"), reproduces)
    assert minimal == ("a", "c")
    assert proof == "all-subsets"


def test_seven_faults_become_two_in_a_real_agent():
    suite = Suite.load(EXAMPLE / "suite.json")
    ids = tuple(f.id for f in suite.scenarios[0].faults)
    report = evaluate(
        suite,
        EXAMPLE / "candidate.py",
        baseline=EXAMPLE / "baseline.py",
        scenario="appointment",
        faults=ids,
        reduce=True,
    )
    assert report.ok, report.summary()
    assert report.reduction["side"] == "baseline"
    assert report.reduction["site"] == "book"
    assert report.reduction["code"] == "extra-write"
    assert report.reduction["proof"] == "all-subsets"
    assert report.reduction["reduced"] == ["old-policy", "lost-reply"]
    assert len(report.trials) < 2 ** len(ids)
    assert len({t.faults for t in report.trials}) == len(report.trials)
    pair = next(t for t in report.trials if list(t.faults) == report.reduction["reduced"])
    assert pair.minimal["baseline"] and pair.change == "fixed"
    assert pair.baseline.writes == ["book", "book", "notify"]
    assert pair.candidate.writes == ["book", "notify"]


def test_no_counterexample_and_tight_budget_are_inconclusive():
    suite = Suite.load(EXAMPLE / "suite.json")
    ids = tuple(f.id for f in suite.scenarios[0].faults)
    clean = evaluate(
        suite, EXAMPLE / "candidate.py", scenario="appointment", faults=ids, reduce=True
    )
    assert clean.exit_code == 2
    exhausted = evaluate(
        suite, EXAMPLE / "baseline.py", scenario="appointment", faults=ids, reduce=True, budget=1
    )
    assert exhausted.exit_code == 2
    assert exhausted.reduction["proof"] == "budget"
