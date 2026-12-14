"""Machine 4 cross-check: the TLA+ invariants hold over the full state
space of the executable mirror — and the mirror itself is tested by
mutation (a broken machine must be caught)."""
from __future__ import annotations

import unittest

from qbeacon.modelcheck import Block, ModelState, _invariants, check_model


class TestModelChecking(unittest.TestCase):
    def test_tiny_model_fully_explored_clean(self):
        report = check_model(planes=2, max_attempts=2, threshold=0)
        self.assertEqual(report["violations"], 0)
        self.assertGreater(report["states"], 10)

    def test_larger_model_still_clean(self):
        report = check_model(planes=3, max_attempts=3, threshold=1)
        self.assertEqual(report["violations"], 0)

    def test_generous_threshold_model_clean(self):
        report = check_model(planes=4, max_attempts=2, threshold=2)
        self.assertEqual(report["violations"], 0)

    def test_mirror_catches_chain_break(self):
        """Mutation: unlink a block. ChainLinked must catch it."""
        bad = ModelState(
            chain=(
                Block(0, -1, False, True),
                Block(1, 0, False, True),
                Block(2, 0, False, True),
            ),
            phase="idle",
            attempts=0,
            last_plane_fails=frozenset(),
        )
        self.assertTrue(any("ChainLinked" in p for p in _invariants(bad)))

    def test_mirror_catches_entropy_claiming_failure_block(self):
        """Mutation: a failure block claiming entropy. The honest-failure
        invariant must catch it."""
        bad = ModelState(
            chain=(Block(0, -1, True, True),),
            phase="idle",
            attempts=0,
            last_plane_fails=frozenset(),
        )
        self.assertTrue(any("FailureBlocksClaimNoEntropy" in p for p in _invariants(bad)))

    def test_mirror_catches_bad_phase(self):
        bad = ModelState((), "mining", 0, frozenset())
        self.assertTrue(any("TypeInv" in p for p in _invariants(bad)))


if __name__ == "__main__":
    unittest.main()
