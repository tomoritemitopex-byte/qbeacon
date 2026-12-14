"""Committee tests: agreement is physics, disagreement is a counted fault."""
from __future__ import annotations

import os
import unittest

try:
    import selene_sim  # noqa: F401
    import guppylang  # noqa: F401

    SELENE_AVAILABLE = True
except ImportError:
    SELENE_AVAILABLE = False

from qbeacon.beacon import BeaconError
from qbeacon.chain import Chain
from qbeacon.committee import (
    BellCommittee,
    HonestDisagreement,
    RoundResult,
    disagreement_threshold,
)
from qbeacon.qccd import H2_1

ZERO_DELAY = type(H2_1)(
    name="test", qubits=2, spam_fidelity=H2_1.spam_fidelity,
    two_qubit_fidelity=H2_1.two_qubit_fidelity, readout_time_ms=0.0,
    gate_time_us=1.0, shuttle_time_us=1.0,
)
FLAKY = type(H2_1)(
    name="flaky", qubits=2, spam_fidelity=0.90,
    two_qubit_fidelity=0.999, readout_time_ms=0.0,
    gate_time_us=1.0, shuttle_time_us=1.0,
)


class TestCommitteeContract(unittest.TestCase):
    def test_needs_a_follower(self):
        with self.assertRaises(BeaconError):
            BellCommittee(["solo"])

    def test_unique_members(self):
        with self.assertRaises(BeaconError):
            BellCommittee(["a", "a"])

    def test_threshold_derived_from_profile(self):
        low = disagreement_threshold(H2_1, 1)
        self.assertGreaterEqual(low, 0.005)
        self.assertLess(low, 0.05)

    def test_failed_round_result_shape(self):
        result = RoundResult(
            lead="a",
            lead_bits=[0] * 256,
            follower_bits={"b": [1] * 256},
            disagreement_rates={"b": 1.0},
            threshold=0.005,
        )
        self.assertFalse(result.passed)


@unittest.skipUnless(SELENE_AVAILABLE, "selene-sim/guppylang not installed")
class TestCommitteeAgreement(unittest.TestCase):
    def test_pair_round_passes_and_mines(self):
        committee = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY, readout_delay_seconds=0.0)
        chain = Chain.genesis(committee)
        chain.mine_block(committee, "lead", [])
        self.assertEqual(chain.verify(), [])
        self.assertIsNotNone(committee.last_result)
        self.assertLess(
            max(committee.last_result.disagreement_rates.values()),
            committee.last_result.threshold,
        )

    def test_three_validators_agree(self):
        committee = BellCommittee(["lead", "val-1", "val-2"], profile=ZERO_DELAY, readout_delay_seconds=0.0)
        chain = Chain.genesis(committee)
        chain.mine_block(committee, "lead", [])
        self.assertEqual(chain.verify(), [])
        self.assertEqual(len(committee.last_result.follower_bits), 2)

    def test_outcomes_unique_across_rounds(self):
        committee = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY, readout_delay_seconds=0.0)
        outcomes = {
            committee.prepare(os.urandom(32), i).read() for i in range(2)
        }
        self.assertEqual(len(outcomes), 2)

    def test_one_read_per_commitment(self):
        from qbeacon.beacon import AlreadyReadError

        committee = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY, readout_delay_seconds=0.0)
        state = committee.prepare(os.urandom(32), 1)
        first = state.read()
        with self.assertRaises(AlreadyReadError):
            state.read()
        self.assertEqual(first, state._outcome)

    def test_uncorrelated_follower_fails_loudly(self):
        """A follower with NO entanglement disagrees ~50% of the time —
        physics' signature of a missing Bell pair. The committee must
        refuse, loudly, after exhausting attempts."""
        from unittest.mock import patch

        committee = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY, readout_delay_seconds=0.0)
        real_run = committee._run_attempt
        attempts = {"n": 0}

        def faulty_run():
            result = real_run()
            attempts["n"] += 1
            bits = result.follower_bits["val-1"]
            result.follower_bits["val-1"] = [b ^ 1 if i % 2 == 0 else b for i, b in enumerate(bits)]
            result.disagreement_rates["val-1"] = (
                sum(1 for a, b in zip(result.lead_bits, result.follower_bits["val-1"]) if a != b)
                / len(result.lead_bits)
            )
            return result

        with patch.object(committee, "_run_attempt", side_effect=faulty_run):
            with self.assertRaises(HonestDisagreement):
                committee.prepare(os.urandom(32), 1)
        self.assertEqual(attempts["n"], committee.max_attempts)


@unittest.skipUnless(SELENE_AVAILABLE, "selene-sim/guppylang not installed")
class TestCommitteeChainIntegration(unittest.TestCase):
    def test_chain_mines_and_verifies_on_committee(self):
        committee = BellCommittee(["lead", "val-1", "val-2"], profile=ZERO_DELAY, readout_delay_seconds=0.0)
        chain = Chain.genesis(committee)
        chain.mine_block(committee, "lead", [])
        chain.mine_block(committee, "lead", [])
        self.assertEqual(chain.verify(), [])
        for block in chain.blocks:
            self.assertEqual(block.backend, "committee")
            self.assertFalse(block.honest_entropy)


if __name__ == "__main__":
    unittest.main()
