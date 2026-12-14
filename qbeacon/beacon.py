"""The beacon: one interface, three backends.

The simulator-first contract lives here. Chain code touches ONLY this
module; tket/selene/qnexus imports belong in backends, never above.
"""
from __future__ import annotations

import hashlib
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

BACKEND_TAG = "qbeacon-beacon-v1"
OUTCOME_BITS = 256
OUTCOME_BYTES = OUTCOME_BITS // 8


def _digest(payload: bytes) -> bytes:
    return hashlib.sha256(payload).digest()


def commitment_of(salt: bytes, serial: int) -> bytes:
    """Public commitment. Reveals nothing about the outcome."""
    return _digest(
        BACKEND_TAG.encode() + b"||" + salt + b"||" + serial.to_bytes(8, "big")
    )


def beacon_of(outcome: bytes, salt: bytes, serial: int) -> bytes:
    """The revealed value: outcome bound to its commitment."""
    return _digest(
        b"beacon||" + outcome + b"||" + salt + b"||" + serial.to_bytes(8, "big")
    )


class BeaconError(Exception):
    pass


class AlreadyReadError(BeaconError):
    """One measurement, one read. Re-reading is physically meaningless."""


class NotReadyError(BeaconError):
    """Readout takes time by physics; asking early is refused, not rushed."""


class UnknownCommitmentError(BeaconError):
    pass


@dataclass(frozen=True)
class Preparation:
    """What a miner publishes at commit time."""
    salt: bytes
    serial: int
    commitment: bytes
    backend: str

    def to_dict(self) -> dict:
        return {
            "salt": self.salt.hex(),
            "serial": self.serial,
            "commitment": self.commitment.hex(),
            "backend": self.backend,
        }


class PreparedState(ABC):
    """A state that exists but has not been read yet."""

    @property
    @abstractmethod
    def preparation(self) -> Preparation: ...

    @abstractmethod
    def read(self) -> bytes:
        """Measure. Returns OUTCOME_BYTES of entropy, exactly once."""


class Beacon(ABC):
    """Entropy source. Implementations: classical, emulated, qpu."""

    name: str

    @abstractmethod
    def prepare(self, salt: bytes, serial: int) -> PreparedState: ...

    @abstractmethod
    def readout_delay_seconds(self) -> float: ...


class ClassicalPrepared(PreparedState):
    def __init__(self, prep: Preparation, rng_seed: bytes):
        self._prep = prep
        self._rng_seed = rng_seed
        self._read = False

    @property
    def preparation(self) -> Preparation:
        return self._prep

    def read(self) -> bytes:
        if self._read:
            raise AlreadyReadError("commitment already read")
        self._read = True
        return _digest(b"classical-outcome||" + self._rng_seed)


class ClassicalBeacon(Beacon):
    """Deterministic PRNG. Entropy is FAKE — dev and tests only."""

    name = "classical"
    honest_entropy = False

    def __init__(self, seed: bytes = b"qbeacon-dev-seed"):
        self._seed = seed

    def prepare(self, salt: bytes, serial: int) -> PreparedState:
        return ClassicalPrepared(
            Preparation(salt, serial, commitment_of(salt, serial), self.name),
            self._seed + salt + serial.to_bytes(8, "big"),
        )

    def readout_delay_seconds(self) -> float:
        return 0.0


class EmulatedPrepared(PreparedState):
    """Honest QCCD rehearsal.

    The outcome is sealed at prepare time from the OS entropy source —
    it exists but nobody, including the miner, has read it. Reading is
    refused until the readout delay elapses and is allowed exactly once.
    Re-rolling means a new prepare: a new commitment, a new cost.
    """

    def __init__(self, prep: Preparation, outcome: bytes, delay: float):
        self._prep = prep
        self._outcome = outcome
        self._delay = delay
        self._ready_at = time.monotonic() + delay
        self._read = False

    @property
    def preparation(self) -> Preparation:
        return self._prep

    def read(self) -> bytes:
        if self._read:
            raise AlreadyReadError("commitment already read")
        remaining = self.time_until_ready()
        if remaining > 0:
            raise NotReadyError(
                f"readout in progress; {self._delay}s honest delay not elapsed"
            )
        self._read = True
        return self._outcome

    def time_until_ready(self) -> float:
        return max(0.0, self._ready_at - time.monotonic())


def await_readout(state: "PreparedState") -> bytes:
    """Block until the readout window closes, then read. A miner waits
    for the hardware; it never shortcuts the read."""
    while True:
        try:
            return state.read()
        except NotReadyError:
            wait = getattr(state, "time_until_ready", lambda: 0.05)()
            time.sleep(wait if wait > 0 else 0.05)


class EmulatedBeacon(Beacon):
    """Default backend: selene's seat until the real emulator is wired in."""

    name = "emulated"
    honest_entropy = False

    def __init__(self, readout_delay_seconds: float = 0.0):
        self._delay = readout_delay_seconds

    def prepare(self, salt: bytes, serial: int) -> PreparedState:
        outcome = os.urandom(OUTCOME_BYTES)
        return EmulatedPrepared(
            Preparation(salt, serial, commitment_of(salt, serial), self.name),
            outcome,
            self._delay,
        )

    def readout_delay_seconds(self) -> float:
        return self._delay


class QpuBeacon(Beacon):
    """Tomorrow's backend: same interface, qnexus -> Quantinuum QCCD.

    Not wired until a Nexus account exists. Fails loudly instead of
    silently faking entropy — a chain must never pretend.
    """

    name = "qpu"
    honest_entropy = True

    def prepare(self, salt: bytes, serial: int) -> PreparedState:
        raise NotImplementedError(
            "qpu backend requires a Quantinuum Nexus account; "
            "wire qnexus.submit + job polling here. "
            "Use the emulated backend until then."
        )

    def readout_delay_seconds(self) -> float:
        raise NotImplementedError("qpu backend not wired")


def make_beacon(backend: str, **kwargs) -> Beacon:
    backends = {
        "classical": ClassicalBeacon,
        "emulated": EmulatedBeacon,
        "qpu": QpuBeacon,
    }
    if backend not in backends:
        raise BeaconError(f"unknown backend {backend!r}; choose from {sorted(backends)}")
    if backend == "emulated":
        return EmulatedBeacon(readout_delay_seconds=kwargs.get("readout_delay_seconds", 0.0))
    return backends[backend]()
