from __future__ import annotations

import json
from xml.etree import ElementTree

import pytest

from agent_chaos_matrix import InvalidCase, Suite, evaluate
from agent_chaos_matrix.cli import SAMPLE, main
from agent_chaos_matrix.output import history, junit, render
from agent_chaos_matrix.service import Service

SUITE = Suite.load(SAMPLE / "suite.json")
BASE, CANDIDATE = SAMPLE / "baseline.py", SAMPLE / "candidate.py"
DEMO = json.loads((SAMPLE / "suite.json").read_text(encoding="utf-8"))


def suite(*, faults=None, **changes):
    item = {
        "id": "probe",
        "input": {},
        "expect": {"result": "done", "writes": []},
        "faults": faults
        if faults is not None
        else [{"id": "offline", "kind": "timeout", "target": "call"}],
    }
    item.update(changes)
    return Suite.parse({"name": "checks", "scenarios": [item]})


def adapter(tmp_path, source):
    p = tmp_path / "fixture.py"
    p.write_text(source, encoding="utf-8")
    return p


@pytest.mark.parametrize(
    "change",
    [
        {"id": "bad id"},
        {"id": "--flag"},
        {"id": "__proto__"},
        {"faults": []},
        {"limits": {"tokens": False}},
        {"limits": {"steps": 5}},
        {"limits": {"calls": -1}},
        {"answers": {"control": 1}},
        {"approvals": {"issue": "unknown"}},
        {"fallbacks": {}},
        {"expect": {"result": "ok"}},
        {"expect": {"result": False, "writes": [{}]}},
        {"input": float("nan")},
        {"wrong": 0},
    ],
)
def test_bad_config(change):
    with pytest.raises(InvalidCase):
        suite(**change)


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "typo"},
        {"at": 0},
        {"kind": "replace"},
        {"kind": "delay", "ms": 0},
        {"kind": "drop", "ms": 3},
        {"target": None},
        {"at": 1.2},
        {"ms": False},
        {"value": {}},
        {"surprise": True},
    ],
)
def test_bad_fault(change):
    with pytest.raises(InvalidCase):
        suite(faults=[{"id": "offline", "kind": "timeout", "target": "call", **change}])


def test_duplicates_not_overwritten(tmp_path):
    source = tmp_path / "duplicate.json"
    source.write_text('{"id":0,"id":0}')
    with pytest.raises(InvalidCase):
        Suite.load(source)
    with pytest.raises(InvalidCase):
        Suite.parse(DEMO | {"scenarios": DEMO["scenarios"] * 2})
    with pytest.raises(InvalidCase):
        suite(faults=[DEMO["scenarios"][0]["faults"][0]] * 2)


def test_alternative_faults_on_one_call_cannot_combine():
    case = SUITE.scenarios[0]
    options = list(case.plans(3))
    assert all(len({f.site for f in plan}) == len(plan) for plan in options)
    assert [len(x) for x in options] == [1] * 4 + [2] * 5 + [3] * 2
    with pytest.raises(InvalidCase):
        list(case.plans(2, ("lost-receipt", "busy-carrier")))
    with pytest.raises(InvalidCase):
        list(case.plans(2, ("no-such-fault",)))


def test_exact_match_is_type_sensitive_and_fallback_must_pair():
    case = suite(
        expect={"result": True, "writes": []},
        fallbacks=[{"result": 1, "writes": [{"name": "record", "payload": {}}]}],
    ).scenarios[0]
    failed = Service(case, (), completed=True, result=1).observe()
    assert failed.status == "violation"
    assert failed.findings[0].code == "missing-write"
    assert Service(case, (), completed=True, result=True).observe().status == "pass"
    assert (
        Service(case, (), completed=True, result=1, effects=[{"name": "record", "payload": {}}])
        .observe()
        .status
        == "degraded"
    )


def op(s, kind, name, **fields):
    return s.handle(dict(kind="op", op=kind, name=name, tokens=0, ms=0, **fields))


def test_ambiguous_timeouts_record_different_consequences():
    def run(kind):
        case = suite(faults=[dict(id="error", kind=kind, target="send")]).scenarios[0]
        s = Service(case, case.faults, started=True)
        reply = op(s, "write", "send", payload={"x": True}, key="same")
        return reply, s

    timeout, before = run("timeout")
    lost, after = run("lost_ack")
    assert (
        timeout == lost == {"error": "timeout", "retry_after_ms": 0}
        or timeout["error"] == lost["error"] == "timeout"
    )
    assert not before.effects and len(after.effects) == 1
    assert op(after, "write", "send", payload={"x": True}, key="same") == {"value": 1}
    assert after.events[-1].outcome == "deduplicated"
    op(after, "write", "send", payload={"x": 1}, key="same")
    assert after.error.code == "key-conflict"


def test_approval_binds_the_exact_payload_even_if_result_looks_correct():
    case = suite(
        answers={"review": True},
        approvals={"publish": "review"},
        expect={"result": "ok", "writes": [{"name": "publish", "payload": 7}]},
    ).scenarios[0]
    s = Service(case, (), started=True)
    op(s, "approval", "review", subject=8)
    op(s, "write", "publish", payload=7, key=None)
    s.handle({"kind": "done", "result": "ok"})
    observation = s.observe()
    assert observation.status == "violation"
    assert observation.findings[0].code == "unapproved-write"
    assert observation.findings[0].step == 2


@pytest.mark.parametrize(
    ("metric", "kind", "fields"),
    [
        ("calls", "tool", {"value": "x"}),
        ("attempts", "tool", {"value": None}),
        ("writes", "write", {"payload": {}, "key": None}),
        ("elapsed_ms", "wait", {}),
        ("tokens", "model", {"value": "a"}),
    ],
)
def test_each_limit_is_a_contract(metric, kind, fields):
    s = Service(suite(limits={metric: 0}).scenarios[0], (), started=True)
    s.handle(dict(kind="op", op=kind, name="task", tokens=10, ms=10, **fields))
    assert s.error.code == "budget-" + metric
    assert s.observe().status == "violation"


def test_matrix_finds_the_interaction_without_overclaiming():
    report = evaluate(SUITE, CANDIDATE, baseline=BASE, jobs=3)
    assert report.ok, report.summary()
    assert len(report.trials) == 37
    pair = next(t for t in report.trials if t.faults == ("stale-route", "lost-receipt"))
    assert pair.baseline.writes == ["ship", "ship"]
    assert pair.baseline.events[2].outcome == "committed-reply-lost"
    assert pair.candidate.writes == ["ship"]
    assert pair.minimal == {"baseline": True, "candidate": False}
    assert pair.change == "fixed"
    assert sum(t.change == "fixed" for t in report.trials) == 9
    assert sum(t.change == "partial" for t in report.trials) == 12
    assert sum(t.candidate.status == "degraded" for t in report.trials) == 9
    masked = next(t for t in report.trials if t.faults == ("try-again", "retry-loop"))
    assert masked.baseline.status == "violation"
    assert not masked.minimal["baseline"]
    assert report.trials[0].attempts == 2
    for result in (report.summary(), json.dumps(report.as_dict()), junit(report), report.html()):
        assert "parcel-8" not in result and "retry-parcel" not in result
    assert int(ElementTree.fromstring(junit(report)).get("skipped")) == 12


def test_reversed_comparison_and_named_reproduction():
    r = evaluate(
        SUITE, BASE, baseline=CANDIDATE, scenario="dispatch", faults=("lost-receipt", "stale-route")
    )
    assert r.exit_code == 1 and len(r.trials) == 4
    assert r.trials[-1].change == "regressed"
    assert r.trials[-1].minimal["candidate"]
    assert "dispatch --faults stale-route,lost-receipt" in r.summary()
    assert 'failures="1"' in junit(r)


def test_unexercised_faults_do_not_pass(tmp_path):
    p = adapter(tmp_path, 'def agent(ctx,request): return "done"')
    r = evaluate(suite(), p)
    assert r.exit_code == 2 and r.trials[-1].candidate.missed == ["offline"]
    assert r.scenarios[0]["candidate_unreached"] == ["offline"]


def test_invalid_fault_operation_is_an_error(tmp_path):
    p = adapter(tmp_path, 'def agent(ctx,request):\n    ctx.read("x",42)\n    return "done"')
    r = evaluate(suite(faults=[{"kind": "lost_ack", "id": "bad", "target": "x"}]), p)
    assert r.exit_code == 2
    assert r.trials[-1].candidate.findings[0].code == "invalid-target"


def test_async_wrap_replacement_skips_original(tmp_path):
    p = adapter(
        tmp_path,
        """
async def agent(ctx,request):
    fired=[]
    async def tool():
        fired.append(1)
        return True
    result=await ctx.wrap("mytool",tool)()
    assert bool(fired) is result
    return "done"
""",
    )
    r = evaluate(
        suite(faults=[{"kind": "replace", "id": "mock", "target": "mytool", "value": False}]), p
    )
    assert r.ok, r.summary()
    assert r.trials[-1].candidate.events[0].outcome == "replace"


def test_clean_fallback_is_not_a_valid_reference(tmp_path):
    p = adapter(tmp_path, 'def agent(ctx,request): return "manual"')
    r = evaluate(suite(fallbacks=[{"result": "manual", "writes": []}]), p)
    assert r.exit_code == 2 and len(r.trials) == 1
    assert "clean control" in r.errors[0]


def test_failure_details_are_bounded(tmp_path):
    p = adapter(
        tmp_path,
        """
def agent(ctx,request):
    try: ctx.read('call','ready')
    except Exception: raise RuntimeError("private fixture text")
    return 'done'
""",
    )
    r = evaluate(suite(), p)
    assert r.exit_code == 1 and r.trials[1].candidate.findings[0].code == "unhandled"
    assert "private fixture text" not in json.dumps(r.as_dict())


def test_named_selection_and_partial_budget():
    for options in (
        {"depth": 4},
        {"jobs": True},
        {"budget": 0},
        {"timeout": -1},
        {"faults": ["a"]},
        {"scenario": "unset"},
    ):
        with pytest.raises(InvalidCase):
            evaluate(SUITE, BASE, **options)
    r = evaluate(SUITE, CANDIDATE, scenario="dispatch", budget=1)
    assert r.exit_code == 2 and len(r.trials) == 2


def test_legacy_cli_and_new_reports_share_one_offline_view(tmp_path, capsys):
    assert main(["init", str(tmp_path / "app")]) == 0
    capsys.readouterr()
    args = [
        "demo",
        "--case",
        "dispatch",
        "--faults",
        "stale-route,lost-receipt",
        "--store",
        str(tmp_path),
        "--json",
        "-",
        "--html",
        str(tmp_path / "r.html"),
    ]
    assert main(args) == 0
    value = json.loads(capsys.readouterr().out)
    assert value["schema"] == "agent-chaos-matrix/v1"
    assert len(history(tmp_path)) == 1
    assert main(args) == 2
    assert main(["history", str(tmp_path), "--html", str(tmp_path / "archive.html")]) == 0
    assert "__DATA__" not in (tmp_path / "archive.html").read_text(encoding="utf-8")
    text = render([{"data": "</script><script>alert(7)</script>"}])
    assert "</script><script>alert(7)" not in text


def test_strict_coverage_requires_even_masked_combinations():
    loose = evaluate(SUITE, CANDIDATE, scenario="handoff")
    strict = evaluate(SUITE, CANDIDATE, scenario="handoff", strict_coverage=True)
    assert loose.ok
    assert strict.exit_code == 2
    assert strict.errors[0].startswith("Strict coverage failed")


def test_inconsistent_faulted_replies_are_not_green(tmp_path):
    runner = adapter(
        tmp_path,
        """
import secrets

def agent(ctx,request):
    try:
        return ctx.read("call","done")
    except Exception:
        return secrets.token_hex(16)
""",
    )
    result = evaluate(suite(), runner, repeat=2)
    assert result.exit_code == 2
    assert result.trials[-1].candidate.findings[-1].code == "unstable"


@pytest.mark.parametrize(
    "binding", ["Client()", "partial(Client(),key='guide')", "delayed, awaitable=True"]
)
def test_injected_values_preserve_awaitable_calls(tmp_path, binding):
    p = adapter(
        tmp_path,
        """
from functools import partial
from agent_chaos_matrix import ToolFailure

class Client:
    async def __call__(self,key="guide"):
        return 9

def delayed():
    return Client()()

async def agent(ctx, request):
    fetch=ctx.wrap("fetch",BINDING)
    try:
        revision=await fetch()
    except ToolFailure:
        return "review"
    return "done" if revision==9 else "review"
""".replace("BINDING", binding),
    )
    spec = suite(
        faults=[
            {"id": "old", "target": "fetch", "kind": "replace", "value": 4},
            {"id": "gone", "target": "fetch", "kind": "empty"},
            {"id": "offline", "target": "fetch", "kind": "timeout"},
        ],
        fallbacks=[{"result": "review", "writes": []}],
    )
    r = evaluate(spec, p)
    assert r.ok, r.summary()
    assert [t.candidate.status for t in r.trials] == ["pass", "degraded", "degraded", "degraded"]
