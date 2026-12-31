"""Real SQLite, real interpreters, no model calls."""

import json
from pathlib import Path

import pytest

from agent_chaos_matrix.recovery import Case, check
from agent_chaos_matrix.recovery.cli import SAMPLES, main

pytestmark = pytest.mark.integration
RETRY = SAMPLES / "retry"
APPROVAL = Case.load(SAMPLES / "case.json")
PUBLICATION = Case.load(RETRY / "case.json")
PAIR = ("commit:reserve#1", "commit:publish#1")


def code(tmp_path: Path, body: str, filename="flow.py") -> Path:
    file = tmp_path / filename
    file.write_text("from langgraph.func import entrypoint\n" + body, encoding="utf-8")
    return file


def test_only_two_crashes_expose_the_incompatible_key():
    r = check(RETRY / "before.py", RETRY / "after.py", PUBLICATION, depth=2, jobs=4)
    assert not r.ok
    assert r.exit_code == 1
    assert len(r.trials) == 13
    assert [t.status for t in r.trials[:4]] == ["match"] * 4
    assert [t.schedule for t in r.trials if t.status != "match"] == [PAIR]
    assert all(len(t.snapshot) == 64 for t in r.trials)
    trial = next(t for t in r.trials if t.schedule == PAIR)
    assert [e.name for e in trial.prefix if e.kind == "kill"] == list(PAIR)
    assert trial.candidate.run.result == trial.baseline.run.result == "queued"
    assert trial.baseline.run.effects == r.control.effects
    assert trial.candidate.run.effects == [*r.control.effects, r.control.effects[-1]]
    assert trial.baseline.run.events[-1].kind == "deduplicate"
    assert trial.baseline.run.events[-1].receipt == 2
    assert trial.candidate.run.events[-1].receipt == 3
    assert trial.candidate.issues[0].code == "extra-write"
    assert "--schedule " + ",".join(PAIR) in r.summary()
    assert "weekly" not in str(r.as_dict())
    assert "weekly" in str(r.as_dict(values=True))


def test_replaying_a_prefix_and_the_fix():
    r = check(RETRY / "before.py", RETRY / "fixed.py", PUBLICATION, schedule=PAIR)
    assert r.ok, r.summary()
    assert [t.schedule for t in r.trials] == [PAIR[:1], PAIR]
    assert [t.candidate.run.result for t in r.trials] == ["queued", "queued"]


def test_two_answers_equal_still_detects_rebinding():
    case = Case(APPROVAL.input, answers={"pdf": False, "email": False})
    r = check(SAMPLES / "before.py", SAMPLES / "after.py", case, cuts=["ask:email#1"])
    assert r.exit_code == 1, r.summary()
    t = r.trials[0]
    assert t.candidate.run.effects == t.baseline.run.effects == []
    assert t.candidate.run.result == t.baseline.run.result
    assert t.candidate.run.prompts == t.baseline.run.prompts
    assert [i.code for i in t.candidate.issues] == ["answer-rebound"]
    assert t.candidate.issues[0].detail == "pdf -> email"


def test_sqlite_commit_points_and_versioned_fix():
    r = check(SAMPLES / "before.py", SAMPLES / "fixed.py", APPROVAL, checkpoints=True, jobs=3)
    assert r.ok, r.summary()
    assert "checkpoint:root#1" in r.selected
    assert "commit:pdf#1" in r.selected
    assert all(t.candidate.run.effects == APPROVAL.expect["effects"] for t in r.trials)


def test_fixed_flow_also_handles_new_requests():
    case = Case(
        {"id": "report-42", "flow_version": 2},
        APPROVAL.answers,
        {**APPROVAL.expect, "prompts": ["email", "pdf"]},
    )
    r = check(SAMPLES / "fixed.py", SAMPLES / "fixed.py", case, cuts=["ask:pdf#1"])
    assert r.ok, r.summary()


def test_raw_interrupt_and_mark_support(tmp_path):
    file = code(
        tmp_path,
        """
from langgraph.types import interrupt

def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def task(data):
        lab.mark("ready")
        confirmed=interrupt({"key": "confirm", "question": "send?"})
        return confirmed
    return task
""",
    )
    r = check(
        file,
        file,
        Case({}, {"confirm": False}, {"result": False}),
        cuts=["mark:ready#1", "ask:confirm#1"],
        redeliver=True,
    )
    assert r.ok, r.summary()
    assert r.selected == ["mark:ready#1", "ask:confirm#1"]
    assert r.control.cuts == [*r.selected, "mark:ready#2"]


def test_irrelevant_user_output_cannot_corrupt_protocol(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_PARENT_PRIVATE", "only-in-parent")
    file = code(
        tmp_path,
        """
import os
def build(lab):
    assert not os.getenv("TEST_PARENT_PRIVATE")
    print("private-user-message")
    os.write(1,b"junk")
    @entrypoint(checkpointer=lab.saver)
    def app(data):
        lab.mark("ok")
        return {"synthetic": data["value"]}
    return app
""",
    )
    r = check(file, file, Case({"value": "</script><script>alert(1)</script>"}), redeliver=True)
    assert r.ok, r.summary()
    assert "alert(1)" not in r.html()
    assert "</script><script>alert" not in r.html(values=True)
    assert "private-user-message" not in r.summary()


def test_repaired_and_both_fail_are_distinct(tmp_path):
    source = """
def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def booking(data):
        lab.effect('book', data, key=KEY)
        return 'ok'
    return booking
"""
    old = code(tmp_path, source.replace("KEY", "None"))
    fixed = code(tmp_path, source.replace("KEY", "'stable'"), "fixed.py")
    # A newly introduced key cannot deduplicate a prior unkeyed write.
    both = check(old, fixed, Case({}), cuts=["commit:*"], redeliver=True)
    assert both.trials[0].status == "both-fail"
    assert both.exit_code == 1
    # An error after recovery can be repaired by the candidate.
    legacy = code(
        tmp_path,
        source.replace("KEY", "'stable'").replace(
            "        lab.effect",
            """        if lab.lookup('book', key='stable'):
            raise ValueError('private-error')
        lab.effect""",
        ),
        "legacy.py",
    )
    repaired = check(legacy, fixed, Case({}), cuts=["commit:*"], redeliver=True)
    assert repaired.ok, repaired.summary()
    assert repaired.trials[0].status == "repaired"
    assert "private-error" not in json.dumps(repaired.as_dict(values=True))


def test_no_green_on_broken_preconditions(tmp_path):
    simple = code(
        tmp_path,
        """
def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def app(data):
        return True
    return app
""",
    )
    none = check(simple, simple, Case({}))
    assert none.exit_code == 2
    assert none.issues[0].code == "no-cuts"
    wrong = check(simple, simple, Case({}, expect={"result": 1}))
    assert wrong.exit_code == 2
    assert wrong.issues[0].code == "result-drift"
    wrong_program = code(tmp_path, "def build(lab): return object()", "bad.py")
    invalid = check(wrong_program, simple, Case({}))
    assert invalid.issues[0].code == "bad-fixture"
    assert invalid.exit_code == 2


def test_non_deterministic_control_stops_the_experiment(tmp_path):
    app = code(
        tmp_path,
        """
import os

def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def run(data):
        lab.mark("started")
        return os.urandom(32).hex()
    return run
""",
    )
    r = check(app, app, Case({}))
    assert r.exit_code == 2
    assert r.issues[0].code == "unstable-control"
    assert not r.trials


def test_unknown_selectors_and_budget_never_silently_pass():
    file = SAMPLES / "before.py"
    r = check(file, file, APPROVAL, cuts=["ask:*", "missing"])
    assert r.exit_code == 2
    assert r.issues[0].code == "unknown-cut"
    bounded = check(file, file, APPROVAL, budget=1)
    assert len(bounded.trials) == 1
    assert bounded.trials[0].status == "match"
    assert bounded.exit_code == 2
    assert bounded.issues[0].code == "trial-budget"
    missing = check(file, file, APPROVAL, schedule=["commit:pdf#1", "never"])
    assert missing.exit_code == 2
    assert missing.issues[0].code == "unreachable-schedule"


def test_timeout(tmp_path):
    file = code(tmp_path, "import time\ntime.sleep(30)")
    r = check(file, file, Case({}), timeout=0.2)
    assert r.exit_code == 2
    assert r.issues[0].code == "timeout"


def test_integrated_cli(tmp_path, capsys):
    dest = tmp_path / "fixture"
    assert main(["init", str(dest)]) == 0
    assert main(["init", str(dest)]) == 2
    capsys.readouterr()
    html = tmp_path / "report.html"
    junit = tmp_path / "report.xml"
    flags = [
        "check",
        str(dest / "before.py"),
        str(dest / "after.py"),
        "--case",
        str(dest / "case.json"),
        "--schedule",
        "ask:email#1",
        "--json",
        "-",
        "--html",
        str(html),
        "--junit",
        str(junit),
    ]
    assert main(flags) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["trials"][0]["candidate"]["writes"] == ["email"]
    assert 'failures="1"' in junit.read_text(encoding="utf-8")
    assert "report-42" not in html.read_text(encoding="utf-8")
    assert main(flags) == 2
    assert main(["demo", "--fixed", "--schedule", "ask:email#1", "--checkpoints"]) == 0


def test_parallel_decisions_in_an_async_graph():
    from pathlib import Path

    example = Path(__file__).resolve().parents[2] / "examples" / "recovery" / "parallel"
    report = check(
        example / "graph.py", example / "graph.py", Case.load(example / "case.json"), cuts=["ask:*"]
    )
    assert report.ok, report.summary()
    assert report.selected == ["ask:editorial#1", "ask:legal#1"]
    assert all(
        t.baseline.run.effects == t.candidate.run.effects == report.control.effects
        for t in report.trials
    )


def test_cannot_consume_someone_elses_answer_silently(tmp_path):
    app = code(
        tmp_path,
        """
def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def app(_):
        return lab.ask("approve")
    return app
""",
    )
    changed = code(
        tmp_path,
        """
def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def app(_):
        return True
    return app
""",
        "changed.py",
    )
    report = check(app, changed, Case({}, answers={"approve": True}))
    assert report.exit_code == 1
    assert report.trials[0].candidate.issues[0].code == "interaction-order"


def test_wheel_worker_never_imports_the_launchers_other_packages(tmp_path, monkeypatch):
    import shutil

    from agent_chaos_matrix.recovery import supervisor

    site = tmp_path / "launcher-site"
    package = site / "agent_chaos_matrix"
    shutil.copytree(
        supervisor._WORKER.parent, package, ignore=shutil.ignore_patterns("__pycache__")
    )
    (site / "langgraph.py").write_text("raise ImportError('wrong environment')")
    monkeypatch.setattr(supervisor, "_WORKER", package / "_worker.py")
    report = check(SAMPLES / "before.py", SAMPLES / "fixed.py", APPROVAL, cuts=["ask:email#1"])
    assert report.ok, report.summary()


def test_unpersisted_start_requires_explicit_redelivery(tmp_path, monkeypatch):
    import sqlite3

    from agent_chaos_matrix.recovery import engine

    app = code(
        tmp_path,
        """
def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def task(data):
        lab.effect('emit',data,key=data["id"])
        return 'done'
    return task
""",
    )
    # Model an early crash before SQLite acquires the input checkpoint. This
    # exercises the boundary independently of the OS scheduler and disk speed.
    real = engine.snapshot
    empty = tmp_path / "empty.sqlite"
    sqlite3.connect(empty).close()
    monkeypatch.setattr(engine, "snapshot", lambda _src, dst: real(empty, dst))
    case = Case({"id": "fixture"})
    default = check(app, app, case, cuts=["commit:*"])
    assert default.exit_code == 2
    assert default.trials[0].error.code == "no-checkpoint"
    retried = check(app, app, case, cuts=["commit:*"], redeliver=True)
    assert retried.ok, retried.summary()
    assert retried.trials[0].prefix[-1].kind == "redeliver"
    assert retried.trials[0].candidate.run.events[-1].kind == "deduplicate"
    assert len(retried.trials[0].candidate.run.effects) == 1
    assert "[redelivered]" in retried.summary()
    assert retried.as_dict()["redeliver"]
    # Redelivery must not silently restart an already paused approval.
    invalid = check(
        SAMPLES / "before.py", SAMPLES / "fixed.py", APPROVAL, cuts=["ask:email#1"], redeliver=True
    )
    assert invalid.exit_code == 2
    assert invalid.trials[0].error.code == "no-checkpoint"


def test_progress_never_corrupts_json(capsys):
    assert (
        main(["demo", "--fixed", "--cut", "ask:email#1", "--progress", "always", "--json", "-"])
        == 0
    )
    out = capsys.readouterr()
    assert json.loads(out.out)["exit_code"] == 0
    assert "Control 1/2" in out.err
    assert "Depth 1 | 1/1 trials | match" in out.err
    assert "report-42" not in out.err


def test_cancel_interrupts_active_revision_and_pending_work(tmp_path):
    import os
    import signal
    import subprocess
    import sys
    import time

    if os.name != "posix":
        pytest.skip("Tests direct delivery of POSIX SIGINT to the supervisor")

    file = code(
        tmp_path,
        """
from pathlib import Path
import time

def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def slow(data):
        if lab.lookup("record",key="job"):
            Path(__file__).with_suffix(".running").touch()
            time.sleep(30)
        lab.effect("record",{},key="job")
        return 1
    return slow
""",
    )
    (tmp_path / "case.json").write_text('{"input":{}}')
    command = [
        sys.executable,
        "-m",
        "agent_chaos_matrix",
        "recovery",
        "check",
        str(file),
        str(file),
        "--case",
        str(tmp_path / "case.json"),
        "--redeliver",
        "--cut",
        "commit:*",
        "--repeat",
        "4",
        "--jobs",
        "2",
        "--progress",
        "always",
    ]
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True
    ) as p:
        try:
            ready = file.with_suffix(".running")
            until = time.monotonic() + 40
            while not ready.exists() and time.monotonic() < until and p.poll() is None:
                time.sleep(0.05)
            assert ready.exists()
            p.send_signal(signal.SIGINT)
            stdout, stderr = p.communicate(timeout=8)
            assert p.returncode == 130
            assert not stdout
            assert b"Traceback" not in stderr
        finally:
            if p.poll() is None:
                p.kill()


def test_cached_bytecode_cannot_mask_a_same_size_edit(tmp_path):
    import os
    import py_compile

    old = code(
        tmp_path,
        """
def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def review(data):
        lab.ask("continue")
        return "GOOD"
    return review
""",
    )
    new = code(
        tmp_path,
        """
from local_helper import value

def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def review(data):
        lab.ask("continue")
        return value
    return review
""",
        "candidate.py",
    )
    helper = tmp_path / "local_helper.py"
    helper.write_text('value = "GOOD"')
    pyc = py_compile.compile(
        str(helper), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP
    )
    from pathlib import Path

    contents = Path(pyc).read_bytes()
    stamp = helper.stat()
    helper.write_text('value = "OOPS"')
    os.utime(helper, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    report = check(old, new, Case({}, {"continue": True}))
    assert report.exit_code == 1, report.summary()
    assert report.trials[0].candidate.run.result == "OOPS"
    assert Path(pyc).read_bytes() == contents


def test_source_change_cannot_be_a_clean_result(tmp_path):
    import shutil

    candidate = tmp_path / "changing.py"
    shutil.copy(SAMPLES / "fixed.py", candidate)
    shutil.copy(SAMPLES / "decision_flow.py", tmp_path)

    def changed(message):
        if message.startswith("Depth 1 | 0/"):
            candidate.write_text("# changed mid-run")

    r = check(SAMPLES / "before.py", candidate, APPROVAL, cuts=["ask:pdf#1"], progress=changed)
    assert r.exit_code == 2
    assert any(i.code == "source-changed" for i in r.issues)
    assert r.trials[0].status == "inconclusive"


def test_cancellation_reaches_a_sleeping_interpreter(tmp_path):
    import sys
    import time
    from concurrent.futures import CancelledError, ThreadPoolExecutor

    from agent_chaos_matrix.recovery.engine import _program
    from agent_chaos_matrix.recovery.supervisor import Session, Workers, World, execute

    file = code(
        tmp_path,
        """
import time
from pathlib import Path

def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def run(data):
        Path(__file__).with_suffix(".ready").touch()
        time.sleep(25)
        Path(__file__).with_suffix(".unwanted").touch()
        return 0
    return run
""",
    )
    session = Session(Case({}), World(), False, False, None)
    group = Workers(tmp_path / "cache")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            execute, _program(file, sys.executable), tmp_path / "worker", session, 60, group
        )
        until = time.monotonic() + 40
        marker = file.with_suffix(".ready")
        try:
            while not marker.exists() and time.monotonic() < until and not future.done():
                time.sleep(0.05)
            assert marker.is_file()
        finally:
            group.stop()
        with pytest.raises(CancelledError):
            future.result(timeout=6)
    assert not file.with_suffix(".unwanted").exists()
