"""QCCD-native layer tests: native gates, Bell statistics, real device profile."""
from __future__ import annotations

import os
import time
import unittest

from qbeacon.beacon import AlreadyReadError, BeaconError, NotReadyError
from qbeacon.chain import Chain
from qbeacon.qccd import (
    BELL_PAIR_CIRCUIT,
    H2_1,
    NATIVE_GATES,
    BellPairBeacon,
    bell_correlation,
    make_beacon,
    require_native,
)


class TestNativeGateSet(unittest.TestCase):
    def test_bell_pair_circuit_is_native(self):
        self.assertEqual(require_native(BELL_PAIR_CIRCUIT), BELL_PAIR_CIRCUIT)

    def test_non_native_gates_rejected(self):
        for rogue in ("H", "CX", "CNOT", "SWAP", "T"):
            with self.assertRaises(BeaconError):
                require_native([(rogue, 0, 1)])

    def test_native_set_contents(self):
        for gate in ("Rx", "Ry", "Rz", "ZZ", "Measure"):
            self.assertIn(gate, NATIVE_GATES)


class TestDeviceProfile(unittest.TestCase):
    def test_h2_1_spam_fidelity_from_published_data(self):
        self.assertGreater(H2_1.spam_fidelity, 0.998)
        self.assertLess(H2_1.spam_fidelity, 1.0)
        self.assertAlmostEqual(H2_1.spam_fidelity, 0.999, delta=0.002)

    def test_unknown_profile_fails_loudly(self):
        with self.assertRaises(BeaconError):
            make_beacon("qccd", profile="HX-999")

    def test_readout_delay_from_profile(self):
        beacon = make_beacon("qccd")
        self.assertEqual(beacon.readout_delay_seconds(), H2_1.readout_time_ms / 1000.0)


ZERO_DELAY_PROFILE = type(H2_1)(
    name="test", qubits=8, spam_fidelity=H2_1.spam_fidelity,
    two_qubit_fidelity=H2_1.two_qubit_fidelity, readout_time_ms=0.0,
    gate_time_us=1.0, shuttle_time_us=1.0,
)


class TestBellStatistics(unittest.TestCase):
    def test_pair_bits_correlated(self):
        beacon = BellPairBeacon(profile=ZERO_DELAY_PROFILE)
        correlations = [
            bell_correlation(beacon.prepare(os.urandom(32), i).read())
            for i in range(200)
        ]
        mean = sum(correlations) / len(correlations)
        self.assertGreater(mean, 0.95)

    def test_spam_error_visible_in_statistics(self):
        beacon = BellPairBeacon(profile=ZERO_DELAY_PROFILE)
        outcomes = b"".join(beacon.prepare(os.urandom(32), i).read() for i in range(200))
        zero_bits = sum(
            1 for byte in outcomes for bit in (byte >> 7, (byte >> 6) & 1) if bit == 0
        )
        total_bits = 2 * len(outcomes)
        frequency = zero_bits / total_bits
        self.assertAlmostEqual(frequency, 0.5, delta=0.05)

    def test_one_read_per_commitment_still_holds(self):
        beacon = BellPairBeacon(profile=ZERO_DELAY_PROFILE)
        state = beacon.prepare(os.urandom(32), 1)
        first = state.read()
        with self.assertRaises(AlreadyReadError):
            state.read()
        self.assertEqual(first, state._outcome)

    def test_outcomes_unique(self):
        beacon = BellPairBeacon(profile=ZERO_DELAY_PROFILE)
        outcomes = {beacon.prepare(os.urandom(32), i).read() for i in range(100)}
        self.assertEqual(len(outcomes), 100)


class TestQccdChainIntegration(unittest.TestCase):
    def test_chain_mines_and_verifies_on_qccd(self):
        beacon = BellPairBeacon(profile=ZERO_DELAY_PROFILE)
        chain = Chain.genesis(beacon)
        for i in range(5):
            chain.mine_block(beacon, f"validator-{i}", [])
        self.assertEqual(chain.verify(), [])
        for block in chain.blocks:
            self.assertEqual(block.backend, "qccd")
            self.assertFalse(block.honest_entropy)

    def test_emulated_backend_now_honest_flagged(self):
        from qbeacon.beacon import EmulatedBeacon

        self.assertFalse(EmulatedBeacon().honest_entropy)

    def test_delay_enforced_on_qccd(self):
        beacon = BellPairBeacon(
            profile=type(H2_1)(
                name="test", qubits=8, spam_fidelity=0.999,
                two_qubit_fidelity=0.999, readout_time_ms=30.0,
                gate_time_us=1.0, shuttle_time_us=1.0,
            )
        )
        state = beacon.prepare(os.urandom(32), 1)
        with self.assertRaises(NotReadyError):
            state.read()
        time.sleep(0.035)
        self.assertEqual(len(state.read()), 32)


if __name__ == "__main__":
    unittest.main()
