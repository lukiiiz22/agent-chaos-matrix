# From a fault plan to a defensible result

The matrix and recovery engines answer related questions. A matrix experiment perturbs the inputs to a running agent. A [recovery experiment](checkpoints.md) kills a worker and tests two recoveries from one persisted state. Their observations share a local workbench, but the claims each test can support differ.

## Start with an independent contract

A trial starts a new Python interpreter. The supervisor owns the fault plan, virtual clock, approval decisions and simulated service ledger. The adapter receives an input and a context. It never receives a list of the faults chosen for this trial.

```text
                             supervisor
       ┌────────────────────────────────────────────────┐
       │ fault rules · call counters · simulated writes │
       │ approval subjects · budgets · expected outcomes│
       └───────────────────────┬────────────────────────┘
                               │ local pipes
                 request ↑     │     ↓ value or fault
                    ┌──────────┴──────────┐
                    │ agent + test doubles│
                    └─────────────────────┘
```

Before experimenting, each revision must meet the primary contract twice without faults. The second run checks result, effects, observed boundary sequence, virtual usage and findings for repeatability. A clean run that requires a fallback is a failed precondition. If controls fail, the matrix stops before drawing conclusions about injected faults.

The supervisor checks an exact combination of projected result and ordered committed writes. JSON types matter. Object order does not. A primary match is a pass. A declared alternative is a safe fallback. A changed payload, extra action, missing action or unexpected result is a violation. Approval and budget checks apply even if an alternative matches.

## Model the acknowledgement gap

```text
timeout        request   →   failure before commit        →   timeout
lost_ack       request   →   committed to fake service    →   timeout
```

In both cases the caller sees `ToolFailure("timeout")`. The service knows which write occurred. A stable (operation, key) pair with an equivalent payload returns the original receipt. A changed payload at the same key is a conflict. A new key creates a new write. No key means every attempt commits.

A simulated service has precisely these semantics. It is not a substitute for testing the behavior of the real provider. A call to `ctx.write` must correspond to a real business mutation, and its key must model the actual retry behavior. Replacing direct calls to a non-idempotent provider with a keyed fake can hide failures.

## Explore interactions

A fault addresses an operation label and the occurrence of that label. Plans contain one fault per site. Alternative outcomes at the same occurrence cannot be tested together. The planner enumerates compatible singletons, pairs and optionally triples. A scenario with four faults, two of them alternatives for the same site, contributes four singletons, five pairs and a control at depth two.

A paired trial gives each revision the same case and fault plan in its own process with a fresh ledger. Its raw execution path may differ. The runner records which injections actually fired. If an earlier error prevents a later lookup, the lookup is unreached. Counting that as a fixed defect would be misleading.

| Classification | Required evidence |
| --- | --- |
| Fixed | A violated baseline, a passing or explicitly degraded candidate, and all requested faults exercised on both sides |
| Regressed | The candidate alone violated its contract with equivalent fault exposure |
| Persistent | Both revisions failed under full exposure. Their symptoms may differ |
| Partial | A fault did not fire on at least one side. Look at the individual outcomes |
| Inconclusive | Worker failure, invalid fixture or unstable repeated experiment |

A red cell is a contract violation for the selected revision. The matrix is symmetric. Its two mirrored cells refer to the same pair. Select a cell to see the actual trace, including the operation that first committed an unexpected write. The diagonal shows single faults, and the table includes all observed trials.

## Minimality and reduction

For ordinary exploration, a failing set earns the **minimal failure** label only if the whole set fired and every strict subset was actually checked and stayed within contract. For three faults that includes the empty control, all three singletons and all three pairs. Unknown or masked subsets block this label.

When a known failure starts with many faults, `--reduce` uses [delta debugging](https://www.st.cs.uni-saarland.de/publications/files/zeller-tse-2002.pdf) to narrow the search. It selects the candidate's first violation, or the baseline's if only the baseline failed. It preserves the finding code and the associated operation site when one exists. A matching code is evidence of a similar symptom, not proof of a shared root cause.

The reducer tries ordered partitions and their complements. It caches each tested set and checks every one-fault removal from the reduced example. If four or fewer faults remain, it also checks every proper subset and can continue shrinking after finding a smaller, non-monotone witness.

| Proof field | Interpretation |
| --- | --- |
| `all-subsets` | Every proper subset of the reported set was exercised and none reproduced the same symptom |
| `one-removal` | Every one-fault removal was exercised and none reproduced the same symptom |
| `unresolved` | At least one required probe was inconclusive or did not exercise its faults |
| `budget` | Search stopped at the configured limit. The best known example can still be replayed |

Other subsets outside the returned set may reproduce the symptom with fewer faults. Even the strongest local proof does not assert a global minimum. The trace shows the successful shrinking steps. Discarded probes remain in the trial table.

## Exit codes and coverage

- **0** means the candidate stayed within contract on the observations collected. The baseline can have findings.
- **1** means the candidate violated a contract.
- **2** means incomplete evidence or invalid input. This takes precedence over 1. Individual findings are retained.

The default marks a suite inconclusive if any configured fault in scope never fired on a required side. An explicit `--faults` selection must also fire in full. A broad sweep can contain partially exercised plans if each individual fault is exercised somewhere else. `--strict-coverage` makes every masked plan block the build. Skipped combinations are visible in the report and unexercised candidate plans without violations are marked skipped in JUnit.

## Reproducibility and boundaries

The harness isolates interpreter imports and working directories, uses a private bytecode cache for the search, and verifies the adapter files have not changed. Freeze imported helpers and dependency environments yourself. The time and token counters are virtual charges supplied by the fixture. They are independent of the wall-clock timeout. The calls observed on one context are serialized at the supervisor. No attempt is made to enumerate thread interleavings.

Limits are 64 scenarios per suite, 32 faults per scenario, 256 observed operations per trial, 64 JSON nesting levels and 1 MiB per case file or protocol message. These bounds protect a local run from accidental runaway work. Workers are trusted Python and can access local resources. Run only isolated test fixtures without production integrations. There is no model judge, production traffic proxy, hosted telemetry or guarantee of real-world reliability.
