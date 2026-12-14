"""The QCCD circuit clock: block time is circuit execution time.

Not a consensus parameter someone chose — a physical accounting of
what the device must do per shot:
  - preparation: native 1Q rotations on the seed ion
  - entanglement: per 2Q gate, shuttle both ions to a gate zone, apply,
    return (QCCD's signature cost — motion)
  - readout: shuttle each ion to a readout zone, measure (the slow part)

The block time of a committee round is the number of bit-planes times
the per-shot duration. Consequences that fall out of physics, not
policy: readouts dominate the clock; bigger committees make slower
blocks, honestly, because more ions must be shuttled and read.

Duration figures come from the device profile; selene's MetricStore
replaces this model with measured durations when wired.
"""
from __future__ import annotations

from .qccd import DeviceProfile, H2_1


def ghz_shot_duration_us(k: int, profile: DeviceProfile = H2_1) -> float:
    """Duration of one GHZ(k) preparation + full-register readout.

    - preparation: h lowered to two native 1Q rotations on the seed ion
    - entanglement: (k-1) 2Q gates, each costing a round-trip shuttle
      of both ions plus the gate itself
    - readout: every ion shuttles to a readout zone and is measured
    """
    if k < 1:
        raise ValueError("ghz needs at least one ion")
    prep = 2 * profile.gate_time_us
    entangle = (k - 1) * (2 * profile.shuttle_time_us + profile.gate_time_us)
    readout = k * (profile.shuttle_time_us + profile.readout_time_ms * 1000.0)
    return prep + entangle + readout


def bell_shot_duration_us(profile: DeviceProfile = H2_1) -> float:
    return ghz_shot_duration_us(2, profile)


def block_time_seconds(
    k: int, planes: int, profile: DeviceProfile = H2_1
) -> float:
    """Committee round duration: planes sequential GHZ shots.
    Shots of a beacon round are sequential on the register — the
    honest model until pipelined scheduling is proven on hardware."""
    if planes < 1:
        raise ValueError("at least one bit-plane per round")
    return planes * ghz_shot_duration_us(k, profile) / 1_000_000.0


def readout_share(k: int, profile: DeviceProfile = H2_1) -> float:
    """Fraction of a GHZ shot spent inside readout zones."""
    total = ghz_shot_duration_us(k, profile)
    if total <= 0:
        return 0.0
    readout = k * (profile.shuttle_time_us + profile.readout_time_ms * 1000.0)
    return readout / total
