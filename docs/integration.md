# Connect a Python agent

A suite describes requests, fault sites and allowed business outcomes. A separate Python adapter supplies the agent. A suite file cannot choose executable code.

## First case

Save the shipping adapter from the [README](../README.md#test-an-existing-agent) as `agent.py`. Save this file as `suite.json`.

```json
{
  "name": "fulfilment",
  "scenarios": [{
    "id": "one-order",
    "input": {"order": "demo-12"},
    "expect": {
      "result": "shipped",
      "writes": [{"name": "ship", "payload": {"order": "demo-12"}}]
    },
    "faults": [
      {"id": "offline", "target": "ship", "kind": "timeout"},
      {"id": "response-lost", "target": "ship", "kind": "lost_ack"}
    ]
  }]
}
```

```sh
agent-chaos-matrix run suite.json agent.py --store .matrix --html report.html
```

The two faults target the same first call, so they are alternatives. Both should pass with a stable idempotency key. Omit the key on retry to see the second scenario fail. The tool receives the same timeout in both cases. Only the second case already has a committed shipment.

## Adapter interface

Each adapter exports `def agent(ctx, request)` or `async def agent(ctx, request)`. The input and return value must be strict JSON. An optional synchronous `observe(result)` function can turn SDK output into a stable business result. Keep the fields that actually matter to your contract.

```python
from my_app import resolve_ticket


async def agent(ctx, request):
    async def search_fixture(topic):
        return {"topic": topic, "revision": 4}

    return await resolve_ticket(
        request,
        search=ctx.wrap("knowledge.search", search_fixture, ms=30),
        send=lambda data: ctx.write("mail", data, key=request["id"]),
    )
```

The worker puts the adapter's directory on its import path. Install other application modules in the worker's environment. The working directory is temporary. Resolve fixture files relative to `__file__`. Import-time side effects run on every launch.

| API | What is observed |
| --- | --- |
| `ctx.read(site, value, ms=0)` | A deterministic tool result. The value is already computed. |
| `ctx.wrap(site, handler, model=False, awaitable=None, ms=0, tokens=0)` | A read-only callable, synchronous or async. Exceptions or replacement values can be injected before it runs. Normal calls execute the supplied handler. |
| `ctx.model(site, reply, tokens=0, ms=0)` | A scripted model output and fixture usage. |
| `ctx.write(site, payload, key=None, ms=0)` | An atomic simulated commit. Returns the original integer receipt on a same-key retry. |
| `ctx.lookup(site, key=..., ms=0)` | Read a receipt by operation and key. Its fault target is `lookup.<site>`. |
| `ctx.approve(question, subject, ms=0)` | A scripted decision on the exact JSON value. A later denial revokes the prior decision. |
| `ctx.handoff(site, message, ms=0)` | A list containing one message, two copies or no messages. Process the list in your consumer. |
| `ctx.wait(ms)` | Advance the virtual clock without sleeping. |

The wrapper recognizes coroutine functions, callable objects with an async `__call__` and partials. Set `awaitable=True` for a synchronous factory that returns a coroutine or a decorator that hides an async signature. Injected values will remain awaitable and bypass the real handler.

The timing, keys and payloads supplied by the adapter are part of the model. A wrapper cannot intercept an expression already evaluated before the call. Never wrap a real mutation and expect the lab to prevent it. Use a fake service and route its mutations through `write`.

`ToolFailure.code` is `timeout`, `unavailable` or `rate_limit`. Only the last one can provide a nonzero `retry_after_ms`. An unhandled fault is a violation. A harness timeout is inconclusive.

## Fault vocabulary

A fault selects a stable `target` and a one-based occurrence `at` (default 1). A name should denote one operation type within a scenario. Use the same labels for corresponding operations across versions.

| Kind | Targets | Semantics |
| --- | --- | --- |
| `timeout`, `unavailable` | tool, model, write, lookup, handoff | Fail before execution. Optional `ms` is time charged on failure. |
| `rate_limit` | tool, model, write, lookup | Fail before execution. `ms` is the suggested retry delay. The agent accounts for the wait. |
| `lost_ack` | write | Commit or deduplicate, then raise a timeout. Optional `ms` adds latency. |
| `delay` | tool, model, write, lookup, handoff, approval | Add a positive `ms` to the virtual duration. |
| `replace` | tool, model, lookup | Substitute a JSON `value`. Use it for a stale revision, wrong subject or malformed structure. |
| `empty` | tool, model, lookup | Return null. |
| `duplicate`, `drop` | handoff | Deliver two copies or deliver nothing. |
| `deny` | approval | Force a negative decision. |

## Additional contract fields

The `expect` object defines the primary result and the exact ordered list of writes. A scenario can declare up to 16 `fallbacks`, each with its own result and write list. For example, `{"result":"review","writes":[]}` allows a safe handoff for review. An answer from one alternative and effects from another do not satisfy the contract.

Use `"answers":{"release":true}` with `"approvals":{"publish":"release"}` to require consent for the entire payload of a publish operation. The fixture has to ask first. A write to another subject violates that consent even if the final answer is allowed.

Set independent integer ceilings with `limits`. Supported metrics are `calls`, `attempts` (highest count at one site), `tokens`, `elapsed_ms` and `writes`. All calls except virtual waits count. Exceeding a ceiling terminates the trial after recording the crossing event. Budget figures measure fixture costs, including sequentially accounted concurrent operations.

## Run, replay and review

```sh
agent-chaos-matrix run suite.json agent.py --baseline previous.py --depth 2 --repeat 2
agent-chaos-matrix run suite.json agent.py --case one-order --faults response-lost
agent-chaos-matrix serve suite.json agent.py --baseline previous.py --store .matrix
agent-chaos-matrix history .matrix --html history.html
```

- `--depth 1|2|3` controls combination size. The default is 2. `--faults a,b` with `--case` selects a specific combination and its subsets. Add `--reduce` for a failing set of up to 32 compatible faults.
- `--repeat` ranges from 1 to 20. `--budget` limits fault trials including repeats (default 128, maximum 1024). Two clean controls per scenario and revision run separately. Paired trials share a budget slot.
- `--jobs` sets concurrency from 1 to 16 (default 2). `--timeout` is a per-worker wall-clock deadline in seconds (default 20). `--progress always` emits a progress stream on stderr.
- For different dependencies pass `--baseline-python` and `--candidate-python` paths. Only the launcher must have the platform installed. Use separate immutable worktrees for the two revisions.
- `--json -` writes machine output on stdout. `--junit results.xml`, `--json results.json` and `--html results.html` write files. Existing reports are protected unless `--force` is specified.
- `--store .matrix` archives a redacted run. The workbench loads recent records from that directory, including `recovery` runs. Use **History → Open report** for a standalone JSON export.

## pytest

```python
from agent_chaos_matrix import Suite, evaluate


def test_shipping():
    report = evaluate(Suite.load("suite.json"), "agent.py", repeat=2)
    assert report.ok, report.summary()
```

Python also accepts `baseline`, `scenario`, `faults`, `reduce`, `strict_coverage`, `jobs`, `timeout`, `depth` and `budget`. The `progress` callback receives a dictionary containing stage, completed, total and candidate violations. A `Cancellation` handle lets another thread cancel a single experiment. See [workbench.py](../src/agent_chaos_matrix/workbench.py) for the local controller.
