"""Selene-engine tests: real simulated Bell physics, device-profile SPAM.

These tests skip (never fake) when selene/guppylang are not installed.
"""
from __future__ import annotations

import os
import unittest

try:
    import selene_sim  # noqa: F401
    import guppylang  # noqa: F401

    SELENE_AVAILABLE = True
except ImportError:
    SELENE_AVAILABLE = False

from qbeacon.beacon import AlreadyReadError, BeaconError, NotReadyError
from qbeacon.chain import Chain
from qbeacon.qccd import H2_1, bell_correlation
from qbeacon.selene_backend import SeleneBeacon, make_beacon

ZERO_DELAY = type(H2_1)(
    name="test", qubits=2, spam_fidelity=H2_1.spam_fidelity,
    two_qubit_fidelity=H2_1.two_qubit_fidelity, readout_time_ms=0.0,
    gate_time_us=1.0, shuttle_time_us=1.0,
)


@unittest.skipUnless(SELENE_AVAILABLE, "selene-sim/guppylang not installed")
class TestSeleneBellPhysics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.beacon = SeleneBeacon(profile=ZERO_DELAY, readout_delay_seconds=0.0)

    def test_bell_correlation_from_real_simulation(self):
        correlations = [
            bell_correlation(self.beacon.prepare(os.urandom(32), i).read())
            for i in range(3)
        ]
        mean = sum(correlations) / len(correlations)
        self.assertGreater(mean, 0.90)

    def test_marginals_are_random(self):
        outcome = self.beacon.prepare(os.urandom(32), 99).read()
        zero_bits = sum(
            1 for byte in outcome for bit in (byte >> 7, (byte >> 6) & 1) if bit == 0
        )
        frequency = zero_bits / (2 * len(outcome))
        self.assertGreater(frequency, 0.30)
        self.assertLess(frequency, 0.70)

    def test_outcomes_unique(self):
        outcomes = {self.beacon.prepare(os.urandom(32), i).read() for i in range(2)}
        self.assertEqual(len(outcomes), 2)

    def test_one_read_per_commitment(self):
        state = self.beacon.prepare(os.urandom(32), 1)
        first = state.read()
        with self.assertRaises(AlreadyReadError):
            state.read()
        self.assertEqual(first, state._outcome)


@unittest.skipUnless(SELENE_AVAILABLE, "selene-sim/guppylang not installed")
class TestSeleneChainIntegration(unittest.TestCase):
    def test_chain_mines_and_verifies_on_selene(self):
        beacon = SeleneBeacon(profile=ZERO_DELAY)
        chain = Chain.genesis(beacon)
        chain.mine_block(beacon, "validator-0", [])
        self.assertEqual(chain.verify(), [])
        for block in chain.blocks:
            self.assertEqual(block.backend, "selene")
            self.assertFalse(block.honest_entropy)


@unittest.skipUnless(SELENE_AVAILABLE, "selene-sim/guppylang not installed")
class TestSeleneContract(unittest.TestCase):
    def test_make_beacon_selene_rung(self):
        from qbeacon.clock import block_time_seconds

        beacon = make_beacon("selene")
        self.assertEqual(beacon.name, "selene")
        self.assertEqual(beacon.readout_delay_seconds(), block_time_seconds(2, 32, H2_1))

    def test_unknown_profile_fails_loudly(self):
        with self.assertRaises(BeaconError):
            make_beacon("selene", profile="HX-999")


class TestHonesty(unittest.TestCase):
    def test_selene_flagged_as_rehearsal(self):
        if not SELENE_AVAILABLE:
            self.skipTest("selene not installed")
        self.assertFalse(SeleneBeacon().honest_entropy)


if __name__ == "__main__":
    unittest.main()
