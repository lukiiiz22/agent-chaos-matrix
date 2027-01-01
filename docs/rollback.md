# A rollback that ran a finished task twice

Can two workers return identical JSON after restoring the same workflow, even though one of them performs an extra operation?

LangGraph [issue #9276](https://github.com/langchain-ai/langgraph/issues/9276) describes completed work running again inside a nested graph. [PR #9315](https://github.com/langchain-ai/langgraph/pull/9315) changed how resume treats previous writes, and shipped in [1.2.16](https://github.com/langchain-ai/langgraph/releases/tag/1.2.16). This is a historical behavior with an upstream fix.

[Inspect all three paired trials in the browser](https://lukiiiz22.github.io/agent-chaos-matrix/#rollback). Choose an attempt to see its shared snapshot, the two runtime versions and the writes before and after restart. Every pair uses a fresh synthetic request. The preview operation records writes in a test double.

## Reproduce

From a checkout, use [uv](https://docs.astral.sh/uv/) and Python 3.11 or 3.12.

```sh
uv run --locked python scripts/verify_history.py
```

The script downloads public packages into two temporary environments and verifies the installed distribution sets differ only in the LangGraph version. It uses `langgraph-checkpoint-sqlite==3.1.0` for both. No production data or model calls are involved. The test intentionally rolls back to an older dependency in an isolated fixture.

[The graph](../examples/recovery/subgraph/graph.py) prepares a preview and asks for publication approval in parallel inside a subgraph. The preview is a simulated, deliberately unkeyed write. A stable return value makes the operation count observable separately from the final state.

1. Start the workflow on **1.2.16**. The preview completes and the workflow waits for approval.
2. Stop the worker at `ask:release#1`. Make two copies of the same SQLite backup and simulated tool history.
3. Decline publication in both copies. Resume one with **1.2.16** and the other with **1.2.15**. Use the identical application file in both workers.

| Observation | Baseline 1.2.16 | Rollback 1.2.15 |
| --- | --- | --- |
| Preview writes before the crash | 1 | 1 |
| Additional writes on resume | 0 | 1 |
| Preview in final state | ready | ready |
| Release approved | false | false |

The script expects exactly this difference three times. The inner check reports a regression. The verification script succeeds only when the expected regression was reproduced. Open `reports/rollback/index.html` for the local evidence or inspect `reports/rollback/result.json`.

Starting with the fixed runtime matters. The reference workflow must pass its own declared contract before Agent Chaos Matrix compares recoveries. Using the affected release to establish the reference could bake the duplicate into the expectation.

This experiment tests one nested graph on two releases. It does not establish a general version ranking. A real preview service might deduplicate by key. The fixture deliberately counts executions so the behavior remains visible.
