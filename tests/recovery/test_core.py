import json
import math
import sqlite3
from contextlib import closing
from xml.etree import ElementTree

import pytest

from agent_chaos_matrix.recovery import Case, InvalidCase, Lab, check
from agent_chaos_matrix.recovery.cli import main
from agent_chaos_matrix.recovery.engine import snapshot
from agent_chaos_matrix.recovery.model import Event, Issue, Report, Run, Trial, encode
from agent_chaos_matrix.recovery.oracle import check_run, evidence, judge, mismatch
from agent_chaos_matrix.recovery.render import junit
from agent_chaos_matrix.recovery.supervisor import Session, World


@pytest.mark.parametrize(
    "body",
    [
        {"input": None},
        {"input": [], "answers": []},
        {"input": {}, "answers": {"not valid": False}},
        {"input": {"value": math.nan}},
        {"input": {}, "expect": {"other": False}},
        {"input": {}, "expect": {"effects": [{"name": "x"}]}},
        {"input": {}, "expect": {"prompts": "approve"}},
        {"input": {}, "expect": {"effects": {}}},
        {"input": {1: "key"}},
        {"input": {"x": (False,)}},
        {"input": "z" * (1024 * 1024 + 1)},
    ],
)
def test_invalid_data(body):
    with pytest.raises(InvalidCase):
        Case(**body)


@pytest.mark.parametrize(
    "body",
    [
        '{"input":{},"input":{}}',
        '{"input":1,"answers":{"x":1,"x":2}}',
        "{}",
        "[]",
        '{"input":1,"unexpected":0}',
    ],
)
def test_json_load_strict(tmp_path, body):
    f = tmp_path / "case.json"
    f.write_text(body)
    with pytest.raises(InvalidCase):
        Case.load(f)


def test_json_preserves_input_order_and_rejects_excessive_nesting():
    assert list(json.loads(encode({"z": True, "a": False}))) == ["z", "a"]
    nested = {}
    for _ in range(68):
        nested = {"x": nested}
    with pytest.raises(InvalidCase):
        encode(nested)


@pytest.mark.parametrize(
    "options",
    [
        {"depth": 0},
        {"depth": 4},
        {"jobs": 0},
        {"jobs": True},
        {"budget": 1025},
        {"repeat": -1},
        {"timeout": 0},
        {"timeout": math.inf},
        {"cuts": "*"},
        {"cuts": ["a"], "schedule": ["a"]},
        {"schedule": "a,b"},
        {"schedule": ["a"] * 4},
    ],
)
def test_invalid_config(options):
    with pytest.raises(InvalidCase):
        check("x", "y", Case({}), **options)


def test_failed_preflight_never_clobbers_inputs(tmp_path, capsys):
    f = tmp_path / "keep.py"
    f.write_text("keep")
    args = ["check", str(f), str(f), "--case", str(f), "--json", str(f), "--force"]
    assert main(args) == 2
    assert f.read_text() == "keep"
    assert "distinct output" in capsys.readouterr().err
    assert main(["demo", "--schedule", ""]) == 2


def test_exact_json_comparison_and_escaped_pointers():
    assert mismatch("test", "result", {"x": True}, {"x": 1}).path == "/result/x"
    assert mismatch("test", "result", 1.0, 1)
    assert mismatch("test", "result", {"a/b~": [None]}, {"a/b~": []}).path == "/result/a~1b~0/0"
    assert mismatch("test", "result", {}, {"x": None}).detail == "unexpected"
    assert mismatch("test", "result", [None], []).detail == "missing"
    assert not mismatch("test", "result", {"a": 1, "b": True}, {"b": True, "a": 1})


def test_interleaving_is_part_of_the_contract():
    ask = Event("ask", "approval", 1)
    decision = Event("bind", "approval", source="approval")
    write = Event("commit", "post", 1)
    old = Run(events=[ask, decision, write], completed=True)
    replay = Run(events=[ask, decision, decision, write], completed=True)
    drift = Run(events=[ask, write, decision], completed=True)
    status, base, changed = judge(old, replay, drift)
    assert status == "regression"
    assert not base.issues
    assert [i.code for i in changed.issues] == ["interaction-order"]
    assert (
        check_run(Run(events=[ask, write], completed=True), evidence(old))[0].code
        == "interaction-order"
    )


@pytest.mark.parametrize(
    ("a", "b", "status"),
    [
        (None, None, "match"),
        (Issue("timeout"), None, "inconclusive"),
        (None, Issue("worker-failure"), "inconclusive"),
        (Issue("workflow-error"), None, "repaired"),
        (Issue("workflow-error"), Issue("workflow-error"), "both-fail"),
        (None, Issue("key-conflict"), "regression"),
    ],
)
def test_judgement_and_junit(a, b, status):
    r = Run(completed=True)
    actual, old, new = judge(
        r, Run(error=a, completed=a is None), Run(error=b, completed=b is None)
    )
    assert actual == status
    report = Report(r, [Trial(("mark:x#1",), 1, status, [], baseline=old, candidate=new)])
    xml = ElementTree.fromstring(junit(report))
    assert int(xml.get("failures")) == int(report.exit_code == 1)
    assert int(xml.get("errors")) == int(report.exit_code == 2)
    assert report.html().count("__REPORT_DATA__") == 0


def test_duplicate_attempts_and_key_scope():
    world = World()
    assert world.commit("write", {"counter": 1, "new": False}, "k") == 1
    other = world.fork()
    assert other.commit("write", {"new": False, "counter": 1}, "k") == 1
    assert other.run.events[-1].kind == "deduplicate"
    assert len(other.run.effects) == 1
    assert other.commit("publish", {"x": 1}, "k") == 2
    assert other.commit("write", {"counter": True, "new": False}, "k") == 1
    assert other.run.error.code == "key-conflict"
    assert world.run.error is None
    assert world.commit("write", {"counter": 1}, None) == 2
    assert world.commit("write", {"counter": 1}, None) == 3
    assert len(other.run.effects) == 2


def test_pending_approval_is_forkable():
    s = Session(Case({}, {"channel": False}), World(), False, False, "ask:channel#1")
    s.handle({"kind": "start", "versions": {}})
    s.handle({"kind": "ask", "name": "channel", "tagged": True})
    assert s.stopped
    fork = s.world.fork()
    assert fork.deliver(s.case)["_acm_prompt"] == "channel"
    assert fork.pending is None
    assert s.world.pending == ("channel", True, None)
    s.world.deliver(Case({}))
    assert s.world.run.error.code == "unanswered"


def test_key_constraints():
    lab = Lab(None, None)
    with pytest.raises(InvalidCase):
        lab.effect("set", {}, key="")
    with pytest.raises(InvalidCase):
        lab.lookup("set", key="")


def test_sqlite_backup_includes_uncheckpointed_wal(tmp_path):
    path = tmp_path / "source.sqlite"
    dest = tmp_path / "backup.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("CREATE TABLE checkpoints (thread_id TEXT)")
        db.execute("CREATE TABLE writes (channel TEXT)")
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("INSERT INTO checkpoints VALUES ('recovery')")
        db.execute("INSERT INTO writes VALUES ('__resume__')")
        db.commit()
        assert (tmp_path / "source.sqlite-wal").stat().st_size > 0
        digest, counts = snapshot(path, dest)
        assert len(digest) == 64
        assert counts == {"checkpoints": 1, "resume": 1, "interrupt": 0}
        db.execute("DELETE FROM writes")
        db.commit()
    with closing(sqlite3.connect(dest)) as backup:
        assert backup.execute("SELECT channel FROM writes").fetchone() == ("__resume__",)


def test_reports_omit_sensitive_payloads():
    base = Run(completed=True, result={"private-field": "private-value"})
    new_run = Run(completed=True, result={"private-field": None})
    status, old, new = judge(base, base, new_run)
    report = Report(base, [Trial(("mark:start#1",), 1, status, [], baseline=old, candidate=new)])
    for text in (junit(report), report.summary(), report.html(), str(report.as_dict())):
        assert "private-field" not in text
        assert "private-value" not in text
    assert "private-field" in report.html(values=True)
    assert "private-value" in report.summary(values=True)


def test_cancel_all_workers_on_one_search_does_not_touch_another(tmp_path):
    import subprocess
    import sys
    from concurrent.futures import CancelledError

    from agent_chaos_matrix.recovery.supervisor import Workers

    scope = Workers(tmp_path)
    cmd = [sys.executable, "-c", "import time; time.sleep(15)"]
    with subprocess.Popen(cmd) as first, subprocess.Popen(cmd) as other:
        try:
            with scope.track(first):
                scope.stop()
                assert first.wait(timeout=4) != 0
                assert other.poll() is None
            with (
                subprocess.Popen(cmd) as nested,
                pytest.raises(CancelledError),
                scope.track(nested),
            ):
                pytest.fail("A cancelled search started another worker")
            assert nested.returncode != 0
        finally:
            other.kill()
