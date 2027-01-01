# Agent Chaos Matrix

[![Tests](https://github.com/lukiiiz22/agent-chaos-matrix/actions/workflows/ci.yml/badge.svg)](https://github.com/lukiiiz22/agent-chaos-matrix/actions/workflows/ci.yml)
[中文上手](docs/zh-CN.md) · [Try the booking puzzle](https://lukiiiz22.github.io/agent-chaos-matrix/booking.html#en) · [Open the workbench demo](https://lukiiiz22.github.io/agent-chaos-matrix/) · [Connect an agent](docs/integration.md) · [Method](docs/method.md) · [Checkpoint recovery](docs/recovery.md)

**Which combination of faults makes your agent do the wrong thing?**

A shipping agent handles a stale routing policy. It also handles a lost receipt. Give it both faults on the same order and it dispatches twice. The response still says `shipped`.

Agent Chaos Matrix runs controlled fault experiments against Python agents. Compare two revisions on the same inputs, check the writes that actually committed to a simulated service, and reduce a failure to a set of faults you can replay in CI.

[![A red cell isolates the stale route and lost receipt. The original commits two shipments and the candidate commits one.](docs/matrix.png)](https://lukiiiz22.github.io/agent-chaos-matrix/)

## Run locally

The core uses the Python 3.11+ standard library. With [uv](https://docs.astral.sh/uv/) and Git, start the local workbench from any directory.

```sh
uvx --from git+https://github.com/lukiiiz22/agent-chaos-matrix@v0.1.0 agent-chaos-matrix serve
```

Open the printed loopback URL, select **New run**, then **Start experiment**. Switch between baseline and candidate, inspect the events behind a failed cell, and rerun just that selection. Runs stay in `.matrix/`. Ctrl+C stops the server and its active experiment.

Prefer the terminal? Install in a test environment or use the [release wheel](https://github.com/lukiiiz22/agent-chaos-matrix/releases/latest).

```sh
python -m pip install "agent-chaos-matrix @ git+https://github.com/lukiiiz22/agent-chaos-matrix@v0.1.0"
agent-chaos-matrix demo --html report.html
```

No model key, hosted account or external service is needed for the built-in examples. The [public demo](https://lukiiiz22.github.io/agent-chaos-matrix/) uses recorded results. The local workbench executes your configured test adapters.

## Start with a failure

```sh
agent-chaos-matrix demo --original --case dispatch --faults stale-route,lost-receipt
```

The original fails only on the combination, so this command exits 1. Remove `--original` to compare the fix. Both smaller sets and the clean control are checked.

| Experiment | What it can reveal |
| --- | --- |
| [Tool calls](https://lukiiiz22.github.io/agent-chaos-matrix/) | A write that committed before the caller saw a timeout |
| [Evidence](https://lukiiiz22.github.io/agent-chaos-matrix/#support) | A confident answer from a stale or missing document |
| [Handoffs](https://lukiiiz22.github.io/agent-chaos-matrix/#handoff) | A repeated delivery or an action on a document nobody approved |
| [Budgets](https://lukiiiz22.github.io/agent-chaos-matrix/#budget) | An extra model attempt that exceeds the token or virtual time budget |
| [MCP](https://lukiiiz22.github.io/agent-chaos-matrix/#mcp) | Stale tool output crossing a real in-memory MCP connection and a Pydantic AI tool loop |
| [Process recovery](https://lukiiiz22.github.io/agent-chaos-matrix/#recovery) | A release that repeats a completed action when an interrupted workflow resumes |

The recorded matrix includes 37 paired trials across four synthetic scenarios. Nine failures have a confirmed fix. Twelve plans are only partially exercised because a branch skips a later call. They are identified separately. These numbers describe the examples, not a reliability score for a model.

## Shrink a noisy incident

Seven disruptions are active in the [appointment example](examples/dispatch). Which ones explain the second booking? The reducer tries subsets in fresh workers and keeps the same observed failure code and operation site.

```sh
# From a checkout with the package installed
agent-chaos-matrix run examples/dispatch/suite.json examples/dispatch/candidate.py \
  --baseline examples/dispatch/baseline.py --case appointment --reduce \
  --faults slow-directory,old-policy,slow-calendar,late-consent,queue-retry,slow-notification,lost-reply
```

The result is `old-policy,lost-reply`. The [recording](https://lukiiiz22.github.io/agent-chaos-matrix/#reduction) shows 17 tested sets, including both singletons and the control. The reducer reports exactly which minimality checks it completed. A different minimal explanation may exist in general. An [independent audit of all 128 subsets](examples/dispatch/README.md#exhaustive-cross-check) confirms this pair accounts for every duplicate in this fixture.

## Test an existing agent

```sh
agent-chaos-matrix init lab
cd lab
agent-chaos-matrix run suite.json candidate.py --baseline baseline.py \
  --json result.json --junit result.xml --html report.html --store .matrix
agent-chaos-matrix serve suite.json candidate.py --baseline baseline.py
```

An adapter exports `agent(ctx, request)`, synchronous or async. Inject a wrapped read-only tool into your code, route mutations to `ctx.write`, and define allowed outcomes independently in JSON. The same interface works with a single revision.

```python
from agent_chaos_matrix import Context, ToolFailure


def agent(ctx: Context, request: dict):
    try:
        ctx.write("ship", request, key=request["order"])
    except ToolFailure:
        ctx.write("ship", request, key=request["order"])
    return "shipped"
```

[Copy the matching case](docs/integration.md#first-case) · [Use pytest](docs/integration.md#pytest) · [Run an MCP tool with Pydantic AI](examples/mcp)

## Test a real process crash

The optional [LangGraph runner](docs/recovery.md) stops a worker before a tool call, after a commit, at an interrupt or at a SQLite checkpoint. It forks the recovered database and service state. One revision can then be tested against the other without changing the pre-crash history.

```sh
python -m pip install "agent-chaos-matrix[recovery] @ git+https://github.com/lukiiiz22/agent-chaos-matrix@v0.1.0"
agent-chaos-matrix recovery demo retry --store .matrix
```

This deliberately exits 1. Append `--fixed` for the compatible upgrade. All four single-crash tests pass on both versions, but one pair exposes a duplicate on the original change. [Inspect a historical LangGraph regression](https://lukiiiz22.github.io/agent-chaos-matrix/#rollback). With the same application code and the same checkpoint, two runtimes returned identical JSON. Only 1.2.15 repeated the completed preview write. The bug was fixed in 1.2.16. [Reproduce the three paired trials](docs/rollback.md).

### What did it miss?

[Share a test result](https://github.com/lukiiiz22/agent-chaos-matrix/issues/new?template=feedback.yml) if the lab missed a failure, flagged a safe fallback or was hard to connect to your workflow. A short synthetic example is enough. No telemetry is required.

## Boundaries

- Only run trusted adapters with synthetic inputs. Processes have your local permissions. Replace real writes, network dependencies and model calls yourself.
- The matrix checks observed outcomes against explicit contracts. Its timing and token counters use fixture values. The recovery runner performs real worker termination. Neither mode predicts production failure probabilities.
- Reports omit raw requests, responses, write payloads and idempotency keys by default. Use non-sensitive operation and scenario names. Review all shared artifacts.
- Exit **0** means the candidate met the tested contracts, including allowed fallback outcomes. **1** means a violation. **2** means inconclusive or invalid. Add `--strict-coverage` to require every planned fault to fire in every matrix trial.

[How evidence is graded](docs/method.md) · [Contribute a reproducer](CONTRIBUTING.md) · [MIT](LICENSE)

An independent project. Names of supported frameworks identify the integrations.
