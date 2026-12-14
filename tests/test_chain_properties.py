"""Machine 3: chain invariants as randomized property tests.

Every invariant the chain claims is attacked here with random data:
random tx sets, random salts, random tampering. The physics gives the
trust; these tests prove the code honors it.
"""
from __future__ import annotations

import os
import random
import time
import unittest

from qbeacon.beacon import (
    AlreadyReadError,
    BeaconError,
    ClassicalBeacon,
    EmulatedBeacon,
    NotReadyError,
    beacon_of,
    commitment_of,
    make_beacon,
)
from qbeacon.chain import Block, Chain, DoubleSpend, Tx


def random_salt() -> bytes:
    return os.urandom(32)


def random_txs(count: int) -> list:
    return [
        Tx(txid=os.urandom(16), sender=f"addr-{os.urandom(4).hex()}", receiver=f"addr-{os.urandom(4).hex()}", amount=random.randint(1, 1000))
        for _ in range(count)
    ]


class TestBeaconContract(unittest.TestCase):
    def test_commitment_binds_salt_and_serial(self):
        for _ in range(50):
            salt, serial = random_salt(), random.randint(0, 2**32)
            backend = make_beacon("emulated")
            state = backend.prepare(salt, serial)
            self.assertEqual(state.preparation.commitment, commitment_of(salt, serial))
            self.assertNotEqual(
                state.preparation.commitment, commitment_of(os.urandom(32), serial)
            )

    def test_beacon_binds_outcome_salt_serial(self):
        backend = EmulatedBeacon()
        for _ in range(50):
            salt, serial = random_salt(), random.randint(0, 2**32)
            state = backend.prepare(salt, serial)
            outcome = state.read()
            self.assertEqual(state.preparation.commitment, commitment_of(salt, serial))
            self.assertEqual(beacon_of(outcome, salt, serial), beacon_of(outcome, salt, serial))
            self.assertNotEqual(
                beacon_of(outcome, salt, serial), beacon_of(os.urandom(32), salt, serial)
            )

    def test_one_read_per_commitment(self):
        backend = EmulatedBeacon()
        state = backend.prepare(random_salt(), 1)
        first = state.read()
        with self.assertRaises(AlreadyReadError):
            state.read()
        self.assertEqual(first, state._outcome)

    def test_outcomes_are_unique_per_prepare(self):
        backend = EmulatedBeacon()
        outcomes = {backend.prepare(random_salt(), i).read() for i in range(100)}
        self.assertEqual(len(outcomes), 100)

    def test_readout_delay_is_enforced(self):
        backend = EmulatedBeacon(readout_delay_seconds=0.15)
        state = backend.prepare(random_salt(), 1)
        with self.assertRaises(NotReadyError):
            state.read()
        time.sleep(0.16)
        self.assertEqual(len(state.read()), 32)

    def test_unknown_backend_fails_loudly(self):
        with self.assertRaises(BeaconError):
            make_beacon("quantum-magic")

    def test_qpu_refuses_to_fake_entropy(self):
        with self.assertRaises(NotImplementedError):
            make_beacon("qpu").prepare(random_salt(), 1)


class TestChainInvariants(unittest.TestCase):
    def mine_random_chain(self, backend, length) -> Chain:
        chain = Chain.genesis(backend)
        for i in range(length):
            chain.mine_block(backend, f"miner-{i}", random_txs(random.randint(0, 4)))
        return chain

    def test_hash_chain_never_breaks(self):
        for backend_name in ("classical", "emulated"):
            chain = self.mine_random_chain(make_beacon(backend_name), 12)
            self.assertEqual(chain.verify(), [])
            for i in range(1, len(chain.blocks)):
                self.assertEqual(chain.blocks[i].prev_hash, chain.blocks[i - 1].hash)

    def test_beacon_binds_in_every_block(self):
        chain = self.mine_random_chain(EmulatedBeacon(), 10)
        for block in chain.blocks:
            self.assertEqual(
                block.preparation.commitment,
                commitment_of(block.preparation.salt, block.preparation.serial),
            )
            self.assertEqual(
                block.beacon,
                beacon_of(block.outcome, block.preparation.salt, block.preparation.serial),
            )

    def test_no_double_spend_accepted(self):
        chain = Chain.genesis(EmulatedBeacon())
        backend = EmulatedBeacon()
        tx = random_txs(1)[0]
        chain.mine_block(backend, "m1", [tx])
        with self.assertRaises(DoubleSpend):
            chain.mine_block(backend, "m2", [tx])
        same_batch = [random_txs(1)[0], random_txs(1)[0]]
        same_batch[1] = same_batch[0]
        with self.assertRaises(DoubleSpend):
            chain.mine_block(backend, "m3", same_batch)

    def test_verify_detects_tampering(self):
        chain = self.mine_random_chain(EmulatedBeacon(), 6)
        victim = random.randint(1, 5)
        original = chain.blocks[victim]
        for mutation in ("outcome", "beacon"):
            saved = getattr(original, mutation)
            object.__setattr__(original, mutation, os.urandom(32))
            problems = chain.verify()
            self.assertTrue(any(str(victim) in p or "unbound" in p for p in problems),
                             f"tampered {mutation} went undetected")
            object.__setattr__(original, mutation, saved)
        self.assertEqual(chain.verify(), [])

    def test_verify_detects_broken_link(self):
        chain = self.mine_random_chain(EmulatedBeacon(), 6)
        victim = random.randint(1, 5)
        saved = chain.blocks[victim].prev_hash
        object.__setattr__(chain.blocks[victim], "prev_hash", os.urandom(32))
        self.assertTrue(chain.verify())
        object.__setattr__(chain.blocks[victim], "prev_hash", saved)
        self.assertEqual(chain.verify(), [])

    def test_height_gaps_rejected(self):
        chain = Chain.genesis(EmulatedBeacon())
        backend = EmulatedBeacon()
        chain.mine_block(backend, "m", [])
        gap = Block(
            height=5,
            prev_hash=chain.tip.hash,
            preparation=backend.prepare(random_salt(), 5).preparation,
            outcome=os.urandom(32),
            beacon=b"\x00" * 32,
            miner="gap",
            transactions=[],
            backend="emulated",
            honest_entropy=True,
        )
        with self.assertRaises(Exception):
            chain.validate_block(gap)

    def test_backend_mismatch_rejected(self):
        chain = Chain.genesis(EmulatedBeacon())
        classical = ClassicalBeacon()
        salt = os.urandom(32)
        state = classical.prepare(salt, 1)
        outcome = state.read()
        rogue = Block(
            height=1,
            prev_hash=chain.tip.hash,
            preparation=state.preparation,
            outcome=outcome,
            beacon=beacon_of(outcome, salt, 1),
            miner="rogue",
            transactions=[],
            backend="classical",
            honest_entropy=False,
        )
        with self.assertRaises(Exception):
            chain.validate_block(rogue)

    def test_genesis_is_well_formed(self):
        for backend_name in ("classical", "emulated"):
            chain = Chain.genesis(make_beacon(backend_name))
            self.assertEqual(chain.blocks[0].height, 0)
            self.assertEqual(chain.blocks[0].prev_hash, b"\x00" * 32)
            self.assertEqual(chain.blocks[0].miner, "genesis")
            self.assertEqual(chain.verify(), [])

    def test_serials_are_heights(self):
        chain = self.mine_random_chain(EmulatedBeacon(), 8)
        for block in chain.blocks:
            self.assertEqual(block.preparation.serial, block.height)


if __name__ == "__main__":
    unittest.main()
