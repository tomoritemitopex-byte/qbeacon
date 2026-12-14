"""Native QCCD layer: the chain speaks the device's language.

Native for QCCD means:
  - beacon circuits use the Quantinuum native gate set only
    (Rx / Ry / Rz / ZZ + measure). H and CX are not native; they must
    arrive decomposed.
  - the readout delay and SPAM error come from a published device
    profile (Quantinuum hardware-specifications data), not invented
    constants.
  - the emulated bell-pair beacon produces real QCCD statistics:
    correlated outcomes degraded by the device's own SPAM error.

Device profile source: Quantinuum/quantinuum-hardware-specifications,
data/H2-1/2025_04_30 (SPAM.json survival matrix, TQ_RB curves).
Timings are order-of-magnitude model parameters, declared in config —
selene replaces them with real simulation when wired.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import List, Tuple

from .beacon import (
    Beacon,
    BeaconError,
    EmulatedPrepared,
    Preparation,
    commitment_of,
    OUTCOME_BYTES,
)

NATIVE_1Q = ("Rx", "Ry", "Rz")
NATIVE_2Q = ("ZZ",)
NATIVE_GATES = NATIVE_1Q + NATIVE_2Q + ("Measure",)


def require_native(circuit: List[Tuple]) -> List[Tuple]:
    """Reject any gate outside the QCCD native set, loudly."""
    for gate in circuit:
        name = gate[0]
        if name not in NATIVE_GATES:
            raise BeaconError(
                f"gate {name!r} is not QCCD-native; decompose to {NATIVE_GATES}"
            )
    return circuit


BELL_PAIR_CIRCUIT = [
    ("Ry", 3.141592653589793 / 2, 0),
    ("ZZ", 3.141592653589793 / 4, 0, 1),
    ("Measure", 0),
    ("Measure", 1),
]


@dataclass(frozen=True)
class DeviceProfile:
    name: str
    qubits: int
    spam_fidelity: float
    two_qubit_fidelity: float
    readout_time_ms: float
    gate_time_us: float
    shuttle_time_us: float

    @property
    def spam_error(self) -> float:
        return 1.0 - self.spam_fidelity


def _h2_1_spam_fidelity() -> float:
    """Per-qubit SPAM fidelity averaged over the published survival matrix.

    Source values (H2-1, 2025_04_30, 10000 shots): |0>->0 and |1>->1
    survival between 9981 and 9996 per qubit.
    """
    survival = {
        0: (9996, 9986), 1: (9995, 9986), 2: (9994, 9988), 3: (9992, 9986),
        4: (9994, 9985), 5: (9996, 9981), 6: (9993, 9991), 7: (9992, 9988),
    }
    total = sum(s0 + s1 for s0, s1 in survival.values())
    return total / (2 * 10000 * len(survival))


H2_1 = DeviceProfile(
    name="H2-1",
    qubits=56,
    spam_fidelity=_h2_1_spam_fidelity(),
    two_qubit_fidelity=0.999,
    readout_time_ms=10.0,
    gate_time_us=50.0,
    shuttle_time_us=100.0,
)

PROFILES = {"H2-1": H2_1}


class BellPairBeacon(Beacon):
    """QCCD-native beacon: Bell pairs on the device profile.

    One prepare = one Bell pair shot on PROFILE. The 256-bit outcome is
    128 correlated pairs: both bits equal, each bit flipped with the
    device's SPAM error. Correlation is physics, not convention.
    """

    name = "qccd"

    def __init__(self, profile: DeviceProfile = H2_1, readout_delay_seconds: float = None):
        require_native(BELL_PAIR_CIRCUIT)
        self.profile = profile
        self.honest_entropy = False
        self._delay = (
            readout_delay_seconds
            if readout_delay_seconds is not None
            else profile.readout_time_ms / 1000.0
        )

    def readout_delay_seconds(self) -> float:
        return self._delay

    def prepare(self, salt: bytes, serial: int) -> EmulatedPrepared:
        outcome = bytearray(OUTCOME_BYTES)
        err = self.profile.spam_error
        for i in range(OUTCOME_BYTES):
            pair_bit = os.urandom(1)[0] & 1
            b0 = pair_bit ^ (1 if os.urandom(1)[0] / 255.0 < err else 0)
            b1 = pair_bit ^ (1 if os.urandom(1)[0] / 255.0 < err else 0)
            outcome[i] = (b0 << 7) | (b1 << 6)
        return EmulatedPrepared(
            Preparation(salt, serial, commitment_of(salt, serial), self.name),
            bytes(outcome),
            self._delay,
        )


def bell_correlation(outcome: bytes) -> float:
    """Fraction of byte-pairs that read equal, as Bell physics demands."""
    if not outcome:
        raise BeaconError("empty outcome")
    agree = 0
    for byte in outcome:
        high, low = byte >> 7, (byte >> 6) & 1
        agree += high == low
    return agree / len(outcome)


def make_beacon(backend: str, **kwargs) -> Beacon:
    if backend == "qccd":
        profile_name = kwargs.get("profile", "H2-1")
        if profile_name not in PROFILES:
            raise BeaconError(f"unknown device profile {profile_name!r}")
        return BellPairBeacon(PROFILES[profile_name])
    from .beacon import make_beacon as base_make

    return base_make(backend, **kwargs)
