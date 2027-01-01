"""The recorded example must support the same claim as the live reproducer."""

import json
import re
from pathlib import Path

from agent_chaos_matrix.recovery.model import Report, Run, Trial
from agent_chaos_matrix.recovery.render import replay_flags


def test_three_independent_attempts_of_one_schedule():
    page = (Path(__file__).parents[1] / "docs" / "index.html").read_text(encoding="utf-8")
    payload = re.search(r'<script type="application/json" id="payload">(.*?)</script>', page, re.S)
    assert payload is not None
    records = json.loads(payload[1])["reports"]
    (case,) = [r for r in records if r.get("example") == "langgraph-rollback"]
    assert case["repeat"] == 3
    trials = case["trials"]
    assert [t["attempt"] for t in trials] == [1, 2, 3]
    assert {tuple(t["schedule"]) for t in trials} == {("ask:release#1",)}
    assert len({t["snapshot"] for t in trials if t["snapshot"]}) == 3
    for trial in trials:
        old, new = trial["baseline"], trial["candidate"]
        assert trial["status"] == "regression"
        assert old["versions"]["langgraph"] == "1.2.16"
        assert new["versions"]["langgraph"] == "1.2.15"
        assert old["result"] == new["result"] == case["control"]["result"]
        assert old["writes"] == ["preview"]
        assert new["writes"] == ["preview", "preview"]
        assert [e["name"] for e in trial["prefix"] if e["kind"] == "commit"] == ["preview"]
        assert not any(e["kind"] == "commit" for e in old["events"])
        assert [e["name"] for e in new["events"] if e["kind"] == "commit"] == ["preview"]


def test_replay_keeps_attempt_count_and_enough_room_for_each_prefix():
    trial = Trial(("commit:reserve#1", "commit:publish#1"), 2, "regression", [])
    report = Report(Run(), [trial], repeat=3)
    assert replay_flags(trial, report) == "--repeat 3 --schedule commit:reserve#1,commit:publish#1"
    report.repeat = 40
    assert (
        replay_flags(trial, report)
        == "--repeat 40 --budget 80 --schedule commit:reserve#1,commit:publish#1"
    )
    report.repeat = 1
    assert replay_flags(trial, report) == "--schedule commit:reserve#1,commit:publish#1"
