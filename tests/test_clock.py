"""Circuit-clock tests: block time is QCCD physics, not a policy number."""
from __future__ import annotations

import unittest

from qbeacon.clock import (
    bell_shot_duration_us,
    block_time_seconds,
    ghz_shot_duration_us,
    readout_share,
)
from qbeacon.committee import BellCommittee
from qbeacon.qccd import H2_1


class TestCircuitClock(unittest.TestCase):
    def test_readout_dominates_the_clock(self):
        """Ion readout is the slow step — the read IS the block time."""
        for k in (2, 3, 5, 10):
            self.assertGreater(readout_share(k), 0.90, f"k={k}")

    def test_block_time_grows_with_committee_size(self):
        """More validators = more ions to shuttle and read. Honest cost."""
        times = [block_time_seconds(k, 256, H2_1) for k in (2, 3, 5, 10)]
        self.assertEqual(times, sorted(times))
        self.assertGreater(times[-1] / times[0], 2.0)

    def test_block_time_scales_linearly_with_planes(self):
        one = block_time_seconds(3, 1, H2_1)
        hundred = block_time_seconds(3, 100, H2_1)
        self.assertAlmostEqual(hundred, one * 100, places=9)

    def test_shuttling_is_visible(self):
        """QCCD's signature: 2Q gates cost motion. Removing shuttle time
        must shrink a GHZ shot — the clock knows ions travel."""
        k = 5
        with_shuttle = ghz_shot_duration_us(k, H2_1)
        no_shuttle = ghz_shot_duration_us(
            k,
            type(H2_1)(
                name="still", qubits=8, spam_fidelity=H2_1.spam_fidelity,
                two_qubit_fidelity=H2_1.two_qubit_fidelity,
                readout_time_ms=H2_1.readout_time_ms,
                gate_time_us=H2_1.gate_time_us, shuttle_time_us=0.0,
            ),
        )
        self.assertLess(no_shuttle, with_shuttle)

    def test_bell_is_ghz_of_two(self):
        self.assertEqual(bell_shot_duration_us(H2_1), ghz_shot_duration_us(2, H2_1))

    def test_h2_1_block_time_is_physical(self):
        """3 validators, 256 planes: readout-bound, milliseconds scale —
        roughly 256 × (prep + entangle + 3 readouts)."""
        t = block_time_seconds(3, 256, H2_1)
        expected = 256 * (
            2 * 50.0 + 2 * (200.0 + 50.0) + 3 * (100.0 + 10_000.0)
        ) / 1_000_000.0
        self.assertAlmostEqual(t, expected, places=6)
        self.assertGreater(t, 5.0)
        self.assertLess(t, 20.0)

    def test_committee_default_delay_is_clock_derived(self):
        committee = BellCommittee(["lead", "val-1", "val-2"])
        self.assertAlmostEqual(
            committee.readout_delay_seconds(),
            block_time_seconds(3, 256, H2_1),
            places=9,
        )


if __name__ == "__main__":
    unittest.main()
