# The consensus spec

`qbeacon_consensus.tla` models the chain's founding act and its rules:

- **BeginRound** — commit to a state whose answer does not exist yet.
- **Read** — physics answers; each bit-plane either agrees across the
  GHZ state or faults (nondeterministic: every profile-legal device
  behaviour is explored).
- **AcceptRound** — disagreement within the SPAM-bound threshold: the
  beacon is revealed. Agreement is statistics, not a vote.
- **FailRound** — disagreement beyond the bound is a device fault:
  re-execute (a new cost) or, exhausted, record a failure block that
  claims **no** entropy.

## Invariants

| Invariant | Promise |
|---|---|
| `ChainLinked` | every block links its predecessor; no gaps, no forks |
| `FailureBlocksClaimNoEntropy` | failure blocks are memory, never entropy |
| `TypeInv` | phases, attempt counts, plane-fault sets stay legal |

## Running TLC

This spec has never been checked by TLC in this sandbox — there is no
JVM here, and the honesty rule is to say so. With Java installed:

```sh
java -cp tla2tools.jar tla2.tla.TLC \
  -config qbeacon_consensus.cfg qbeacon_consensus.tla
```

Suggested model constants (keep Planes tiny — the fault subset space is
2^Planes):

```
CONSTANTS
  Validators = {"lead", "val1"}
  Planes = 2
  MaxAttempts = 2
  Threshold = 0
```

## The executable mirror

`qbeacon/modelcheck.py` mirrors the same actions and invariants and is
exhaustively checked in CI (`tests/test_modelcheck.py`) for tiny models —
including mutation tests proving the checker catches a broken chain link
and an entropy-claiming failure block. TLC remains the full-fidelity
run; the mirror keeps the invariants from rotting between TLC runs.
