# Seven faults, two bookings

A field-service agent consults the schedule and routing policy, gets consent, and hands an appointment to a dispatcher. During an incident the calendar is slow, a queue redelivers and several other faults overlap. The appointment is booked twice.

From the root of a checkout, run the original and candidate on the same fault set.

```sh
uv run --locked agent-chaos-matrix run examples/dispatch/suite.json examples/dispatch/candidate.py \
  --baseline examples/dispatch/baseline.py --case appointment --reduce \
  --faults slow-directory,old-policy,slow-calendar,late-consent,queue-retry,slow-notification,lost-reply \
  --html appointment.html
```

The [recorded experiment](https://lukiiiz22.github.io/agent-chaos-matrix/#reduction) narrows seven faults to two in 17 tested sets. The legacy dispatcher computes a regional retry key under an old routing policy. If the booking committed and the response was lost, the second key creates a duplicate booking. Under either fault alone it behaves correctly.

The candidate first looks up the original receipt. If it exists, the worker skips the second booking. The lookup in this fixture is authoritative. A production service with stale read replicas would need a different guarantee. The example intentionally leaves that assumption visible in [dispatch.py](dispatch.py).

The example uses simulated decisions and writes only. See [the proof definitions](../../docs/method.md#minimality-and-reduction) before interpreting a reduction.

## Exhaustive cross-check

```sh
uv run --locked python scripts/verify_reduction.py
```

This separate audit runs every subset of the seven configured disruptions in both versions. It checks the actual ordered writes directly, including payloads, and requires every selected fault to fire. It also checks that both versions returned `scheduled`.

| Conditions | Sets | Original | Candidate |
| --- | ---: | --- | --- |
| Old policy and lost reply both active | 32 | Two bookings | One booking |
| At least one of the pair absent | 96 | One booking | One booking |

All 128 sets include the same notification expectation. The other five disruptions can each be on or off without changing this result. Exhaustion establishes that the two selected faults are necessary and sufficient for this particular duplicate in this finite fixture. The general reducer does not assume that property.
