"""Selene engine: the emulated backend stops rehearsing and simulates.

One prepare = one Bell-pair shot batch through Quantinuum's selene
emulator: the guppy program compiles to HUGR, selene lowers it to the
QCCD-native gate set (RX/RZZ/RZ + measure) and runs it on the Quest
statevector backend. The correlated pairs are produced by simulated
quantum physics; the device profile's SPAM error is applied as the
readout channel on top. Nothing here invents correlations.

selene must fail loudly if absent — a chain never silently fakes
entropy. Tests skip (never fake) when selene is not installed.
"""
from __future__ import annotations

import os
import tempfile
from typing import Optional

from .beacon import (
    Beacon,
    BeaconError,
    EmulatedPrepared,
    OUTCOME_BYTES,
    Preparation,
    commitment_of,
)
from .qccd import H2_1, DeviceProfile, bell_correlation  # noqa: F401

_ENGINE = None


def _bell_program():
    from guppylang import guppy
    from guppylang.std.builtins import result
    from guppylang.std.quantum import cx, h, measure, qubit

    @guppy
    def bell_pair() -> None:
        q0 = qubit()
        q1 = qubit()
        h(q0)
        cx(q0, q1)
        m0 = bool(measure(q0))
        m1 = bool(measure(q1))
        result("m0", m0)
        result("m1", m1)

    return bell_pair.compile()


def get_engine():
    """Build the selene executable once per process; reuse for all shots."""
    global _ENGINE
    if _ENGINE is None:
        try:
            import selene_sim
            from selene_sim import IdealErrorModel, Quest, SimpleRuntime

            hugr = _bell_program()
            _ENGINE = (
                selene_sim.build(
                    hugr,
                    name="qbeacon-bell",
                    build_dir=tempfile.mkdtemp(prefix="qbeacon-selene-"),
                    simulator=Quest(random_seed=None),
                    error_model=IdealErrorModel(),
                    runtime=SimpleRuntime(random_seed=None),
                ),
                Quest,
                IdealErrorModel,
                SimpleRuntime,
            )
        except Exception as exc:
            raise BeaconError(
                f"selene engine unavailable: {exc}; "
                "install selene-sim + guppylang — the chain never fakes entropy"
            ) from exc
    return _ENGINE


def _apply_spam(bits: bytes, profile: DeviceProfile) -> bytes:
    err = profile.spam_error
    out = bytearray(len(bits))
    for i, byte in enumerate(bits):
        b0 = (byte >> 7) & 1
        b1 = (byte >> 6) & 1
        if os.urandom(1)[0] / 255.0 < err:
            b0 ^= 1
        if os.urandom(1)[0] / 255.0 < err:
            b1 ^= 1
        out[i] = (b0 << 7) | (b1 << 6)
    return bytes(out)


def bell_shots(n_shots: int):
    """One batch of Bell-pair shots. Returns [(m0, m1), ...] — the raw
    correlated readout the whole committee machinery is built on."""
    inst, Quest, IdealErrorModel, SimpleRuntime = get_engine()
    try:
        shots = inst.run_shots(
            simulator=Quest(random_seed=None),
            n_qubits=2,
            n_shots=n_shots,
            error_model=IdealErrorModel(),
            runtime=SimpleRuntime(random_seed=None),
        )
        pairs = []
        for shot in shots:
            if len(pairs) >= n_shots:
                break
            values = dict(shot)
            pairs.append((int(values["m0"]), int(values["m1"])))
    except BeaconError:
        raise
    except Exception as exc:
        raise BeaconError(f"selene shot batch failed: {exc}") from exc
    if len(pairs) < n_shots:
        raise BeaconError(
            f"selene returned {len(pairs)} of {n_shots} shots; refusing to pad"
        )
    return pairs


class SeleneBeacon(Beacon):
    """QCCD beacon engine-backed by selene: real simulation, real statistics."""

    name = "selene"
    honest_entropy = False

    def __init__(self, profile: DeviceProfile = H2_1, readout_delay_seconds: Optional[float] = None):
        self.profile = profile
        from .clock import block_time_seconds

        self._delay = (
            readout_delay_seconds
            if readout_delay_seconds is not None
            else block_time_seconds(2, OUTCOME_BYTES, profile)
        )

    def readout_delay_seconds(self) -> float:
        return self._delay

    def prepare(self, salt: bytes, serial: int) -> EmulatedPrepared:
        pairs = bell_shots(OUTCOME_BYTES)
        outcome = bytearray(OUTCOME_BYTES)
        for i, (m0, _m1) in enumerate(pairs):
            outcome[i] = (m0 << 7) | (_m1 << 6)
        return EmulatedPrepared(
            Preparation(salt, serial, commitment_of(salt, serial), self.name),
            _apply_spam(bytes(outcome), self.profile),
            self._delay,
        )


def make_beacon(backend: str, **kwargs):
    if backend == "selene":
        profile_name = kwargs.get("profile", "H2-1")
        from .qccd import PROFILES

        if profile_name not in PROFILES:
            raise BeaconError(f"unknown device profile {profile_name!r}")
        return SeleneBeacon(PROFILES[profile_name])
    from .qccd import make_beacon as qccd_make

    return qccd_make(backend, **kwargs)
