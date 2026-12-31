# LangGraph checkpoint recovery

Agent Chaos Matrix compares what two releases do with the same in-flight work. Use it when changing a graph, persistence dependency, approval order, tool wrapper or idempotency policy. Use regular fresh-input tests for work that starts on the new version.

## Run a recovery drill

From a checkout, `uv sync --locked` includes the optional LangGraph dependencies for development. For an installed package, enable the recovery extra.

```sh
python -m pip install "agent-chaos-matrix[recovery] @ git+https://github.com/lukiiiz22/agent-chaos-matrix@v0.1.0"
agent-chaos-matrix recovery demo retry --store .matrix --html retry.html
agent-chaos-matrix recovery demo retry --fixed --store .matrix
```

The first command that runs a demo intentionally exits 1. The next one checks the compatible change. Open the reports from History in the workbench or combine them with `agent-chaos-matrix history .matrix --html comparison.html`. The [checkpoint method](checkpoints.md) explains how real worker termination differs from a simulated timeout.

Try an editable approval example with `agent-chaos-matrix recovery init review`. Run `agent-chaos-matrix recovery check review/before.py review/after.py --case review/case.json`. Swap `after.py` for `fixed.py` to preserve decisions on older tasks.

## A test adapter per revision

Each path passed to `check` is a trusted Python file. Its directory is on the worker's import path. Put a small `build(lab)` factory beside the app or install the local project into that revision's virtual environment. The temporary working directory is empty apart from recovery state. Resolve fixture files relative to `__file__`.

For example, an app that already accepts a mail client and approval function can keep both outside the test harness.

```python
from myapp import make_workflow


def build(lab):
    def send(report_id, subject):
        return lab.effect("mail", {"subject": subject}, key=report_id)

    graph = make_workflow(send=send, approve=lab.ask)
    return graph.compile(checkpointer=lab.saver)


def observe(result):
    return {"status": result["status"]}
```

The app remains responsible for the semantics of the idempotency key. If the real adapter passes no key, omit it here. Giving every mock a new deduplication guarantee can hide the exact bug you are trying to detect.

The harness runs a single thread ID per physical database. It requires the returned compiled graph or entrypoint to use the supplied saver. Existing checkpointers, custom stores and production snapshots are outside this interface. Imported modules are real code. Use deterministic fixtures and inject test doubles for every dependency that could mutate state, spend money or send data.

### API surface

| Call | Contract |
| --- | --- |
| `lab.ask("publish")` | Named interrupt. Returns a scripted JSON answer to your application and records which question originally requested it. |
| `lab.effect("notify", payload, key=job_id)` | Commit a simulated write with an optional nonempty string key. Returns a receipt number. |
| `lab.lookup("notify", key=job_id)` | Read the prior receipt, or `None` if no such keyed write exists. |
| `lab.mark("parsed")` | Make a custom boundary eligible for process termination. |
| `lab.saver` | A synchronous or asynchronous SQLite saver chosen by the factory signature. |
| `observe(result)` | Optional synchronous module-level projection. Keep only stable fields your application promises to preserve. |

A raw LangGraph `interrupt("publish")` or `interrupt({"key": "publish", ...})` also works. The key must be a short, stable label. A raw answer cannot be traced to the code that consumes it. Use `lab.ask` when verifying the identity of a decision matters. It passes a tagged envelope through LangGraph and unwraps it for your application. This changes the shape of the test checkpoint. Keep instrumentation consistent across revisions.

Labels start with a letter, digit, underscore or hyphen and may include dots or slashes. Use at most 96 ASCII characters. Labels, operation names and exception classes appear in reports. Avoid personal data, secrets and dynamic text in them. A raw, untagged answer cannot be null.

### Asynchronous graphs and parallel approvals

Declare `async def build(lab)` for an asynchronous graph. The driver uses `AsyncSqliteSaver` and `ainvoke`. It processes concurrent pending interrupts one at a time in label order, routing the selected answer by interrupt ID while a batch has multiple prompts. Use distinct labels. The [parallel editorial example](../examples/recovery/parallel/graph.py) starts two review nodes together.

```sh
agent-chaos-matrix recovery check examples/recovery/parallel/graph.py examples/recovery/parallel/graph.py \
  --case examples/recovery/parallel/case.json --cut 'ask:*'
```

The lab calls are synchronous handshakes with the supervisor. Timing-sensitive applications can behave differently under instrumentation. The test explores the selected serial decision order only.

## Cases

The JSON case file has three fields.

- `input` is the non-null JSON value passed to the original workflow.
- `answers` maps stable labels to decisions. The driver answers a repeated prompt with the same value, then checks the observed prompt history. Missing answers fail that path.
- `expect` is optional. Any supplied `result`, `prompts` or `effects` must match the uninterrupted baseline before testing begins. Effects are ordered objects with `name` and `payload`. Omitting a field means the original execution defines the reference for it.

Keep all results and payloads representable in strict JSON. Use an explicit projection for message objects, timestamps and random IDs. An overly narrow projection can hide business differences, so assert effects separately.

## Check a pull request

Create separate working directories for the base revision and the proposed change. Pass the same old request to both via a single case file.

```sh
agent-chaos-matrix recovery check ../base/test_adapter.py ./test_adapter.py \
  --case ../base/cases/renewal.json \
  --base-python ../base/.venv/bin/python \
  --candidate-python .venv/bin/python \
  --cut 'commit:*' --depth 2 --jobs 2 \
  --json reports/renewal.json --junit reports/renewal.xml --html reports/renewal.html
```

Both workers need Python 3.11+, LangGraph and its SQLite checkpointer plus their own app dependencies. Only the launcher needs Agent Chaos Matrix installed. On Windows the interpreter path is typically `.venv\Scripts\python.exe`. Invoking a worker with an explicit path preserves the virtual environment.

Use separate source trees when comparing different versions of a local package. A relative file import can otherwise accidentally point both workers at the same code. Worker environments do not inherit service credentials or the caller's `PYTHONPATH`. This is hygiene, not containment. Use isolated infrastructure and no secrets for code review workflows.

## pytest

```python
from pathlib import Path
from agent_chaos_matrix.recovery import Case, check


def test_approval_upgrade():
    sample = Path(__file__).parent / "review"
    report = check(
        sample / "before.py",
        sample / "fixed.py",
        Case.load(sample / "case.json"),
        cuts=["ask:*"],
        repeat=2,
    )
    assert report.ok, report.summary()
```

`check` returns a `Report`. The API exposes `exit_code`, `trials`, `issues`, `summary()`, `as_dict()` and `html()`. The in-memory report contains fixture data. Share only reviewed, redacted exports. Invalid configuration raises `InvalidCase` before workers start.

## Search controls

| Option | Behavior |
| --- | --- |
| `--cut 'before:*'` | Filter the first level with a case-sensitive glob. Repeat the flag for a union. Quote globs in a shell. |
| `--schedule commit:reserve#1,commit:publish#1` | Replay exact cut IDs in sequence. Do not combine with a cut filter or a depth greater than one. |
| `--depth 2` | Search one to three levels, including all shorter prefixes. The retry demo defaults to two and other runs default to one. |
| `--checkpoints` | Include successful SQLite checkpoint puts. Reuse this flag when replaying such cuts. |
| `--redeliver` | Model a queue that resends the original request when the first checkpoint was never persisted. Default behavior is inconclusive. |
| `--repeat 5` | Repeat the search up to 100 times. A changed schedule set or status makes the search inconclusive. |
| `--budget 64` | Maximum trials including repetitions, 1 to 1024. If the search cannot finish, exit 2. |
| `--jobs 2` | Run 1 to 16 trials concurrently. Each worker uses a separate folder and database. |
| `--progress auto` | Display control checks and completed trials on an interactive terminal. Use `always` for line-based stderr in CI or `never` to silence it. |
| `--timeout 30` | Per-worker deadline in seconds, above zero and at most 3600. |
| `--json -` | Emit only JSON on standard output. Use a file path to also print the terminal summary. |
| `--html FILE`, `--junit FILE` | Write an offline trace comparison or CI results. Use new paths or explicitly replace them with `--force`. |
| `--values` | Include result projections, effect payloads and exact differences in JSON, HTML and terminal output. JUnit stays redacted. |

The progress counter starts over at each depth. Recovery can expose new cuts, so the number of deeper trials is unknown at the start. Progress stays on stderr. Press Ctrl+C to stop the current search and its workers. Cancelling the CLI exits 130 without writing a partial success report. Python callers can use `check(..., progress=callback)` to receive plain messages on the calling thread.

## Read the machine output

The JSON schema identifier is `agent-chaos-matrix/recovery/v1`. The uninterrupted run is `control`. Each trial has a `schedule`, `attempt`, `status`, snapshot fingerprint and storage counts. Its `prefix` contains the common history up through the final kill. Each branch's `events` contains only its suffix. Each branch's `writes` includes the whole history, including writes committed before any crash. A failed prefix may have no branches at all. Check the top-level `issues` and `exit_code` as well as individual trials.
