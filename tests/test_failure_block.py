"""Honest failure blocks (open question c): the chain records what the
device did, and survives it."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

try:
    import selene_sim  # noqa: F401
    import guppylang  # noqa: F401

    SELENE_AVAILABLE = True
except ImportError:
    SELENE_AVAILABLE = False

from qbeacon.beacon import BeaconError
from qbeacon.chain import Chain, ChainError, InvalidBeacon
from qbeacon.committee import BellCommittee, HonestDisagreement
from qbeacon.qccd import H2_1

ZERO_DELAY = type(H2_1)(
    name="test", qubits=2, spam_fidelity=H2_1.spam_fidelity,
    two_qubit_fidelity=H2_1.two_qubit_fidelity, readout_time_ms=0.0,
    gate_time_us=1.0, shuttle_time_us=1.0,
)
REASON = "committee failed after 3 attempts (threshold 0.0111): val-1=0.520"


@unittest.skipUnless(SELENE_AVAILABLE, "selene-sim/guppylang not installed")
class TestFailureBlockContract(unittest.TestCase):
    def test_failure_block_links_and_verifies(self):
        beacon = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY)
        chain = Chain.genesis(beacon)
        block = chain.mine_failure_block(beacon, REASON)
        self.assertTrue(block.failure)
        self.assertEqual(block.transactions, [])
        self.assertEqual(block.outcome, b"")
        self.assertEqual(block.miner, "committee")
        self.assertEqual(chain.verify(), [])
        self.assertEqual(block.height, chain.tip.height)

    def test_failure_then_recovery(self):
        beacon = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY)
        chain = Chain.genesis(beacon)
        chain.mine_block(beacon, "lead", [])
        chain.mine_failure_block(beacon, REASON)
        chain.mine_block(beacon, "lead", [])
        self.assertEqual(chain.verify(), [])
        self.assertEqual(
            [b.failure for b in chain.blocks], [False, False, True, False]
        )

    def test_tampered_failure_marker_detected(self):
        beacon = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY)
        chain = Chain.genesis(beacon)
        chain.mine_failure_block(beacon, REASON)
        chain.blocks[1].failure_reason = "tampered story"
        self.assertTrue(chain.verify())

    def test_failure_block_rejects_transactions(self):
        beacon = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY)
        chain = Chain.genesis(beacon)
        block = chain.mine_failure_block(beacon, REASON)
        from qbeacon.chain import Tx

        object.__setattr__(
            block, "transactions", [Tx(txid=os.urandom(16), sender="a", receiver="b", amount=1)]
        )
        with self.assertRaises(ChainError):
            chain.validate_block(block)

    def test_failure_block_backend_mismatch_rejected(self):
        from qbeacon.beacon import ClassicalBeacon

        beacon = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY)
        chain = Chain.genesis(beacon)
        with self.assertRaises(ChainError):
            chain.mine_failure_block(ClassicalBeacon(), REASON)


@unittest.skipUnless(SELENE_AVAILABLE, "selene-sim/guppylang not installed")
class TestNodeRecordsCommitteeFaults(unittest.TestCase):
    def test_exhausted_round_becomes_failure_block(self):
        committee = BellCommittee(["lead", "val-1"], profile=ZERO_DELAY)
        chain = Chain.genesis(committee)

        def always_faulty():
            from qbeacon.committee import RoundResult

            return RoundResult(
                lead="lead",
                lead_bits=[0] * 256,
                follower_bits={"val-1": [1] * 256},
                disagreement_rates={"val-1": 1.0},
                threshold=0.005,
            )

        with patch.object(committee, "_run_attempt", side_effect=always_faulty):
            with self.assertRaises(HonestDisagreement):
                committee.prepare(os.urandom(32), 1)
        block = chain.mine_failure_block(committee, REASON)
        self.assertTrue(block.failure)
        self.assertEqual(chain.verify(), [])


if __name__ == "__main__":
    unittest.main()
