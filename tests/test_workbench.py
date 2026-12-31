import json
import threading
import time
from contextlib import contextmanager
from http.client import HTTPConnection

from agent_chaos_matrix import Suite
from agent_chaos_matrix.cli import SAMPLE
from agent_chaos_matrix.output import history
from agent_chaos_matrix.workbench import Workbench, server_for


@contextmanager
def live(tmp_path):
    bench = Workbench(
        Suite.load(SAMPLE / "suite.json"),
        SAMPLE / "candidate.py",
        tmp_path,
        dict(baseline=SAMPLE / "baseline.py", budget=48, jobs=2),
    )
    with server_for(bench) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:

            def send(method, path, body=None, origin=True, host=None):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
                headers = {"Content-Type": "application/json"}
                if origin:
                    headers["Origin"] = f"http://127.0.0.1:{server.server_port}"
                if host:
                    headers["Host"] = host
                try:
                    conn.request(method, path, None if body is None else json.dumps(body), headers)
                    r = conn.getresponse()
                    raw = r.read()
                    return r.status, raw.decode("utf-8") if path == "/" else json.loads(raw)
                finally:
                    conn.close()

            yield send
        finally:
            server.shutdown()
            thread.join()
            bench.close()


def test_live_run_and_file_history(tmp_path):
    with live(tmp_path) as api:
        status, page = api("GET", "/")
        assert status == 200 and "Agent Chaos Matrix" in page
        assert api("GET", "/api/history")[1] == []
        assert (
            api(
                "POST",
                "/api/start",
                {"scenario": "dispatch", "faults": ["stale-route", "lost-receipt"]},
            )[0]
            == 202
        )
        until = time.monotonic() + 50
        while time.monotonic() < until:
            status, state = api("GET", "/api/status")
            if state["stage"] != "running":
                break
            time.sleep(0.1)
        assert state["stage"] == "finished"
        assert state["exit_code"] == 0
        records = api("GET", "/api/history")[1]
        assert len(records) == 1 and records[0]["id"] == state["id"]
        assert len(records[0]["trials"]) == 4
    assert history(tmp_path) == records


def test_restrict_operations_to_preconfigured_suite(tmp_path):
    with live(tmp_path) as api:
        assert api("GET", "/api/status", host="other.invalid")[0] == 403
        assert api("POST", "/api/start", {}, origin=False)[0] == 403
        for bad in [
            {"candidate": "other.py"},
            {"scenario": "unknown"},
            {"depth": 0},
            {"repeat": True},
            {"scenario": "dispatch", "faults": ["busy-carrier", "lost-receipt"]},
            {"faults": ["unconfigured"]},
        ]:
            assert api("POST", "/api/start", bad)[0] == 400
        assert api("POST", "/api/start", {})[0] == 202
        assert api("POST", "/api/start", {})[0] == 409
        assert api("POST", "/api/cancel", {})[0] == 202
    assert history(tmp_path) == []


def test_history_skips_an_invalid_record_and_unrelated_files(tmp_path):
    (tmp_path / ("a" * 32 + ".json")).write_text('{"schema":"incomplete"}')
    (tmp_path / ("b" * 32 + ".json")).write_text("{")
    (tmp_path / "unrelated.json").write_text('{"schema":"agent-chaos-matrix/v1"}')
    assert history(tmp_path) == []
