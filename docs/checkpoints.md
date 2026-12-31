# What a recovery comparison establishes

A normal replay can end successfully while an external write happened twice. A failed restart can also predate the change being reviewed. Agent Chaos Matrix keeps those two questions separate.

## One trial

```text
base, uninterrupted ──► prompts, decisions, writes, projected result
       repeat once ──► reject observable instability

base, fresh process ──► stop at a blocking message ──► kill and wait
                                                      │
                           closed SQLite backup + external ledger
                                  ┌───────────────────┴─────────┐
                             copy A                         copy B
                           resume base                 resume candidate
                                  └──── compare each to control ┘
```

The parent runs the old workflow twice with the same synthetic input and scripted answers. Optional `expect` fields must agree with the first control. The controls must agree on boundary events, the order of externally observable interactions, the committed effects and the projected result. Two runs can reject some noisy fixtures. They cannot prove determinism.

For each selected boundary the parent runs another worker. A request and reply use private copies of the worker's standard pipes. While the calling thread is waiting for the reply, the supervisor stops the worker. On POSIX it uses [Popen.kill](https://docs.python.org/3/library/subprocess.html#subprocess.Popen.kill) and verifies the SIGKILL exit status. A Windows virtual environment may run the interpreter behind a launcher process. There the worker reads a termination frame and calls `os._exit(86)` directly inside the blocked call, before the application receives its result. The supervisor verifies the exit code. Unrelated threads may have made progress. The protocol serializes observed calls, without freezing the whole process atomically.

The parent recovers the SQLite file with the [backup API](https://sqlite.org/backup.html). Copying only a live main file could omit commits still in the write-ahead log. It runs `quick_check`, counts committed rows for the test thread and hashes the closed backup. Both workers receive a separate byte copy. The parent also deep-copies the fake service, counters and pending human decision. No process memory, application files, remote state or random generator state are restored.

The snapshot fingerprint identifies the database within this trial. Fresh runs can have different checkpoint IDs and timestamps. The hash is not an expected value across machines. Storage counts cover all retained rows across checkpoint history, including nested graphs. A resume row count alone cannot establish which node used a decision.

### Before the initial checkpoint

An early tool or marker may be reached before the initial input is durable. By default Agent Chaos Matrix reports `no-checkpoint` and refuses to attribute an outcome to either revision. If the real deployment reliably replays an unacknowledged input, `--redeliver` models that contract. When an intact image has no checkpoint, both revisions receive the original input and retain every already committed external write. Look for `[redelivered]` in the summary or `redeliver` in the trace. Missing or corrupted databases, missing state after an earlier durable checkpoint and outstanding human decisions remain inconclusive. Enabling this option for an application with no such queue could hide lost requests.

## Boundaries

Each observed site has an occurrence counter across the full history, including recoveries.

| Cut | Last thing known before termination |
| --- | --- |
| `ask:approve#1` | The graph returned a pending interrupt. No answer was delivered yet. |
| `before:publish#1` | The fake tool received a request and has not committed it. |
| `commit:publish#1` | The service committed a write. The caller has not received the receipt. |
| `mark:staged#1` | The workflow reached an explicit `lab.mark("staged")`. |
| `checkpoint:root#1` | A root SQLite saver put returned. Requires `--checkpoints`. |
| `checkpoint:nested#1` | A put with a nonempty checkpoint namespace returned. Requires `--checkpoints`. |

The fake service scopes idempotency keys to an operation name. A retry with the same key and structurally identical payload returns its original receipt. Reusing that key with a different payload fails the run. Without a key every attempt commits. Receipts are positive integers local to one history. A deduplicated request has a `before` boundary but no additional `commit` boundary.

Workers use `durability="sync"`. For an approval cut, the new process delivers the saved answer through `Command(resume=...)`. At other cuts, it invokes the graph with `None` to resume the latest checkpoint. It never supplies an earlier `checkpoint_id` to rewind history. Rewinding and resuming have [different semantics](https://docs.langchain.com/oss/python/langgraph/use-time-travel).

## Source isolation

Each search starts with an empty Python bytecode cache in its private temporary directory. Workers reuse that cache only within the search. Disabling bytecode writes alone still allows Python to read timestamp-based cache entries left by another process. Editing a file within one second while preserving its byte length could otherwise replay old code and report a false match.

The supervisor also checks the contents of both adapter files at worker startup and again after the search. A detected change makes the result inconclusive. Keep the rest of each source tree and interpreter environment stable. Helper files and installed packages are not monitored for changes during the run.

## Search

Start with the cuts found on the uninterrupted old run. Each recovered **baseline** can expose new cuts. Enqueue these after all shorter histories. The prefix image can be reused for siblings, so a two-crash test does not rebuild the first crash from scratch.

For a schedule `A,B`, the old program hits A, restarts with the old program, then hits B. Both versions are tested independently from B. The switch occurs at the **last** crash. A mixed deployment that already ran the candidate before B is a different experiment.

The search enumerates observed boundaries to a maximum depth of three. It does not permute threads, enumerate possible model outputs or infer missing sites. A breadth-first failure has minimal depth among the searched histories, subject to the filters, stability and budget. One targeted replay also evaluates each required prefix. The supervisor rejects unknown first cuts, unreachable suffixes, divergent prefixes and truncated searches.

A full search runs two controls plus up to three processes per trial. A trial can end early on incomplete evidence. The `--jobs` limit applies to concurrent trials. Each one runs its workers sequentially. Each worker has a separate timeout including startup. The process protocol accepts JSON frames up to 1 MiB, 64 nesting levels and a bounded event history (512 events). Use `observe` for a small projection.

## Oracle

A trial compares each recovered history to the uninterrupted original. The original is a useful reference only when it represents the intended business rule. Supply independent expectations when possible.

- Compare prompt labels, then check the origin of every tagged answer consumed through `lab.ask`. Even two equal booleans can belong to different questions.
- Compare ordered writes including their payloads, with type-sensitive JSON equality. A replayed attempt that reuses a receipt is harmless under this contract.
- Check the relative order of prompts, first named decision consumption and committed writes. Re-reading an already consumed approval during node replay does not itself fail a test.
- Compare the final projection. Report the first differing JSON pointer per channel with `--values`. Missing keys and null values differ, as do `false`, `0` and `0.0`.

The ordering is intentionally strict. Concurrent effects with equivalent but varying orders can make a control unstable. Move the observation to a deterministic boundary or narrow the case. A label identifies one logical question. Give distinct prompts distinct labels, including loop iterations.

Workers use synthetic SQLite state. The supervisor never deserializes application checkpoint payloads. **Run trusted adapters only.** The working directory is temporary and the environment is filtered, but application imports can still reach the network and local resources. A timeout kills the worker, not arbitrary processes spawned by user code. Do not launch subprocess trees or real infrastructure from a fixture.

## A timing-sensitive example

`examples/recovery/answer-window` places a marker right after a native interrupt returns. Killing the worker there can lead to a repeated question even with unchanged code. Run it from the repository root.

```sh
uv run --locked agent-chaos-matrix recovery check examples/recovery/answer-window/graph.py examples/recovery/answer-window/graph.py \
  --case examples/recovery/answer-window/case.json --cut 'mark:*' --repeat 12 --json window.json
```

Inspect `trials[].storage.resume` beside `trials[].status`. During development one run saw 10 matching recoveries with a resume row and 2 repeated prompts without one. Both branches re-asked in those two trials. This is one timing sample, not an estimate of the frequency in another system. You may see only matches. Changing the marker or adding tracing can change the timing. Repeated searches that disagree about schedules or verdicts exit 2.
