# qbeacon

A chain whose trust root is physics, not math.

Every block's entropy comes from a quantum measurement. The computation is
fast; reading the answer is slow — the read IS the block time. Nobody can
precompute a measurement that has not happened, and nobody can re-roll one
without redoing the whole computation. That kills grinding and precompute
by construction.

Built on the Quantinuum stack, nothing else:

- `tket` / `pytket` — circuit authoring and compilation
- `selene` — classical emulator for hybrid quantum computation (today's engine)
- `qnexus` — submits the same circuits to real QCCD hardware tomorrow
- `guppylang` + `HUGR` — quantum-classical programs with a proof-bearing IR

## The loop: commit → read → reveal

1. **Commit.** A miner prepares a state and publishes a commitment
   (hash of salt + circuit + serial). The answer does not exist yet.
2. **Read.** Measurement happens. Slow by physics; honestly simulated as a
   forced, config-declared delay under emulation. One read per commitment.
3. **Reveal.** The outcome becomes the block beacon, bound to the commitment.

Re-rolling means re-preparing: a new commitment, a new cost. Mining cost is
the number of preparations, exactly as on hardware.

## The simulator-first contract

Nothing outside `qbeacon/backends/` imports tket, selene, or qnexus. Chain,
node, and consensus speak only to the `Beacon` interface. Hardware day is a
config change, not a rewrite.

Backends:

| backend | engine | status |
|---|---|---|
| `classical` | deterministic PRNG | dev/tests only — entropy is fake, flagged in every block |
| `emulated` | sealed-outcome rehearsal | default — one-shot read, forced delay |
| `qccd` | **native QCCD** | Bell-pair beacon on the H2-1 native gate set (Rx/Ry/Rz/ZZ), readout delay + SPAM error from the published H2-1 device profile |
| `qpu` | qnexus → Quantinuum QCCD | stub; same interface, wired when accounts exist |

`honest_entropy` is `True` only when a real quantum device performed the
readout. Every emulated backend — including `qccd` — wears `False`: until
hardware, the chain refuses to claim physics it did not run.

## Honest limits (read before trusting)

- Under classical emulation a node controls its own entropy source, so a
  *fully malicious local miner* could fabricate outcomes. This is the known
  open question (a) in TOM-36. v0 assumes a trusted node; the adversarial
  protocol (salt-binding + multi-validator read agreement) is a build phase,
  not an afterthought.
- Verification uses the published single-shot readout plus commitment
  binding. Full state tomography is never used — it is exponentially
  expensive and unnecessary.

## The Five Machines (Golden Rule)

1. **Polyglot router** — the beacon interface IS the router: sim → emulator → QPU.
2. **Elm** — N/A: no UI layer yet. Justified per PR until one exists.
3. **Property tests** — heaviest machine here. Chain invariants (hash chain
   unbroken, no double-spend, beacon binds to commitment, one read per
   commitment, no read before the delay) are tested from the first commit.
4. **TLA+ / load** — consensus spec once more than one validator exists.
5. **Runtime walk (SOL gate)** — every PR boots the node, mines, verifies,
   and replays; claims must match observations.

## Run

```sh
python -m unittest discover -s tests -v
python -m qbeacon mine --blocks 3
python -m qbeacon verify --blocks 3
```

Tracked in Linear as TOM-36.
