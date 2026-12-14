"""Beacon committee: multi-validator agreement (TOM-36 open question b).

Physics answer: the committee shares a GHZ state — (|00..0> + |11..1>)/√2
across K validators. Every shot yields K bits that an ideal device
FORCES to agree; the device profile's SPAM error only ever breaks
agreement at a known, tiny, independent rate per readout. Agreement is
not a vote — it is an expectation from quantum mechanics, and
deviations beyond it are device faults, counted as such.

Consensus rule (v0):
  - a round passes when every follower's disagreement rate with the
    lead stays under the profile-derived statistical threshold;
  - a failed round costs a full re-execution (new shot batch, new cost)
    up to max_attempts; exhausting them fails loudly and honestly —
    the on-chain failure block is the next rung (question c).

The GHZ program is generated per committee size, compiled to HUGR and
executed on selene's Quest statevector backend — the same physics that
will run on QCCD hardware, where one GHZ shot is one distributed
readout across the ion register.
"""
from __future__ import annotations

import importlib.util
import os
import tempfile
from dataclasses import dataclass
from typing import Dict, List, Tuple

from .beacon import (
    Beacon,
    BeaconError,
    EmulatedPrepared,
    OUTCOME_BYTES,
    Preparation,
    commitment_of,
)
from .qccd import H2_1, DeviceProfile


class HonestDisagreement(BeaconError):
    """Validators disagreed beyond what SPAM error can explain."""


def disagreement_threshold(profile: DeviceProfile, followers: int) -> float:
    """Per (lead, follower) bit: each readout flips independently with
    probability spam_error, so P(disagree) ~ 2·err·(1-err). Threshold =
    expectation + 6 sigma of the binomial over 256 bit-planes, floored
    at 0.5% — generous to physics, hostile to faults."""
    planes = OUTCOME_BYTES * 8
    p = 2 * profile.spam_error * (1 - profile.spam_error)
    sigma = (p * (1 - p) / planes) ** 0.5
    return max(0.005, p + 6 * sigma)


def _spam_flip(bit: int, profile: DeviceProfile) -> int:
    return bit ^ 1 if os.urandom(1)[0] / 255.0 < profile.spam_error else bit


def _pack(bits: List[int]) -> bytes:
    if len(bits) != OUTCOME_BYTES * 8:
        raise BeaconError(f"expected {OUTCOME_BYTES * 8} bits, got {len(bits)}")
    return bytes(
        int("".join(str(b) for b in bits[base : base + 8]), 2)
        for base in range(0, OUTCOME_BYTES * 8, 8)
    )


_GHZ_ENGINES: Dict[int, tuple] = {}


def _ghz_source(k: int) -> str:
    decls = "\n".join(f"    q{i} = qubit()" for i in range(k))
    cxs = "\n".join(f"    cx(q0, q{i})" for i in range(1, k))
    results = "\n".join(
        f'    result("v{i}", bool(measure(q{i})))' for i in range(k)
    )
    return (
        "from guppylang import guppy\n"
        "from guppylang.std.quantum import cx, h, measure, qubit\n"
        "from guppylang.std.builtins import result\n\n"
        f"@guppy\n"
        f"def ghz_{k}() -> None:\n"
        f"{decls}\n"
        f"    h(q0)\n"
        f"{cxs}\n"
        f"{results}\n"
    )


def _ghz_engine(k: int) -> tuple:
    """Compile + build the GHZ(k) selene executable once per size."""
    if k not in _GHZ_ENGINES:
        try:
            import selene_sim
            from selene_sim import IdealErrorModel, Quest, SimpleRuntime

            build_dir = tempfile.mkdtemp(prefix=f"qbeacon-ghz{k}-")
            src_path = os.path.join(build_dir, f"ghz_{k}.py")
            with open(src_path, "w") as fh:
                fh.write(_ghz_source(k))
            spec = importlib.util.spec_from_file_location(
                f"qbeacon_ghz_{k}", src_path
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            program = getattr(module, f"ghz_{k}")
            instance = selene_sim.build(
                program.compile(),
                name=f"qbeacon-ghz{k}",
                build_dir=build_dir,
                simulator=Quest(random_seed=None),
                error_model=IdealErrorModel(),
                runtime=SimpleRuntime(random_seed=None),
            )
            _GHZ_ENGINES[k] = (instance, Quest, IdealErrorModel, SimpleRuntime)
        except Exception as exc:
            raise BeaconError(
                f"GHZ engine for {k} validators unavailable: {exc}"
            ) from exc
    return _GHZ_ENGINES[k]


def ghz_shots(k: int, n_shots: int) -> List[Tuple[int, ...]]:
    """n_shots GHZ readouts, each a k-tuple of correlated bits."""
    instance, Quest, IdealErrorModel, SimpleRuntime = _ghz_engine(k)
    try:
        shots = instance.run_shots(
            simulator=Quest(random_seed=None),
            n_qubits=k,
            n_shots=n_shots,
            error_model=IdealErrorModel(),
            runtime=SimpleRuntime(random_seed=None),
        )
        out = []
        for shot in shots:
            if len(out) >= n_shots:
                break
            values = dict(shot)
            out.append(tuple(int(values[f"v{i}"]) for i in range(k)))
    except BeaconError:
        raise
    except Exception as exc:
        raise BeaconError(f"GHZ shot batch failed: {exc}") from exc
    if len(out) < n_shots:
        raise BeaconError(
            f"selene returned {len(out)} of {n_shots} GHZ shots; refusing to pad"
        )
    return out


@dataclass
class RoundResult:
    lead: str
    lead_bits: List[int]
    follower_bits: Dict[str, List[int]]
    disagreement_rates: Dict[str, float]
    threshold: float

    @property
    def outcome(self) -> bytes:
        return _pack(self.lead_bits)

    @property
    def passed(self) -> bool:
        return all(r <= self.threshold for r in self.disagreement_rates.values())


class BellCommittee(Beacon):
    """K validators sharing GHZ states; the lead's plane is the beacon."""

    name = "committee"

    def __init__(
        self,
        members: List[str],
        profile: DeviceProfile = H2_1,
        max_attempts: int = 3,
        readout_delay_seconds: float = None,
    ):
        if len(members) < 2:
            raise BeaconError("a committee needs a lead and at least one follower")
        if len(set(members)) != len(members):
            raise BeaconError("committee members must be unique")
        self.members = list(members)
        self.profile = profile
        self.max_attempts = max_attempts
        from .clock import block_time_seconds

        self._delay = (
            readout_delay_seconds
            if readout_delay_seconds is not None
            else block_time_seconds(len(members), OUTCOME_BYTES * 8, profile)
        )
        self.honest_entropy = False
        self.last_result = None

    def readout_delay_seconds(self) -> float:
        return self._delay

    def _run_attempt(self) -> RoundResult:
        lead = self.members[0]
        followers = self.members[1:]
        planes = OUTCOME_BYTES * 8
        raw = ghz_shots(len(self.members), planes)
        lead_bits = [_spam_flip(s[0], self.profile) for s in raw]
        follower_bits = {
            f: [_spam_flip(s[i + 1], self.profile) for s in raw]
            for i, f in enumerate(followers)
        }
        rates = {
            f: sum(1 for a, b in zip(lead_bits, follower_bits[f]) if a != b)
            / planes
            for f in followers
        }
        return RoundResult(
            lead,
            lead_bits,
            follower_bits,
            rates,
            disagreement_threshold(self.profile, len(followers)),
        )

    def prepare(self, salt: bytes, serial: int) -> EmulatedPrepared:
        threshold = disagreement_threshold(self.profile, len(self.members) - 1)
        faults: List[str] = []
        for _attempt in range(self.max_attempts):
            result = self._run_attempt()
            self.last_result = result
            if result.passed:
                return EmulatedPrepared(
                    Preparation(salt, serial, commitment_of(salt, serial), self.name),
                    result.outcome,
                    self._delay,
                )
            faults.append(
                ", ".join(f"{f}={r:.3f}" for f, r in result.disagreement_rates.items())
            )
        raise HonestDisagreement(
            f"committee failed after {self.max_attempts} attempts "
            f"(threshold {threshold:.4f}): {faults}"
        )


def make_beacon(backend: str, **kwargs):
    if backend == "committee":
        members = kwargs.get("members")
        if not members:
            raise BeaconError("committee backend requires --validators")
        return BellCommittee(
            members,
            profile=kwargs.get("profile", H2_1),
            max_attempts=kwargs.get("max_attempts", 3),
        )
    from .selene_backend import make_beacon as selene_make

    return selene_make(backend, **kwargs)
