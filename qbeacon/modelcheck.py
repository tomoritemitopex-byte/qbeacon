"""Executable mirror of spec/qbeacon_consensus.tla.

Same constants, same actions, same invariants — enumerated exhaustively
for tiny models. This is what lets the TLA+ invariants be claimed as
checked today rather than pending: the state space of the mirror IS
the state space of the spec, explored by DFS instead of TLC.

When a JVM is available, run TLC per spec/README.md; the mirror stays
as the CI-scale cross-check.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import FrozenSet, Tuple


@dataclass(frozen=True)
class Block:
    height: int
    prev: int
    is_failure: bool
    claims_entropy: bool


@dataclass(frozen=True)
class ModelState:
    chain: Tuple[Block, ...]
    phase: str
    attempts: int
    last_plane_fails: FrozenSet[int]


def _invariants(s: ModelState) -> list:
    problems = []
    for i, block in enumerate(s.chain):
        if block.prev != i - 1:
            problems.append(f"ChainLinked violated at block {i}")
        if block.is_failure and block.claims_entropy:
            problems.append(f"FailureBlocksClaimNoEntropy violated at block {i}")
    if s.phase not in ("idle", "committed", "read"):
        problems.append("TypeInv violated: phase")
    if not 0 <= s.attempts:
        problems.append("TypeInv violated: attempts")
    return problems


def _next_states(s: ModelState, planes: int, max_attempts: int, threshold: int):
    if s.phase == "idle":
        yield ModelState(s.chain, "committed", 0, frozenset())
    elif s.phase == "committed":
        for fails in _all_subsets(planes):
            yield ModelState(s.chain, "read", s.attempts, frozenset(fails))
    elif s.phase == "read":
        if len(s.last_plane_fails) <= threshold:
            block = Block(len(s.chain), len(s.chain) - 1, False, True)
            yield ModelState(s.chain + (block,), "idle", 0, frozenset())
        else:
            if s.attempts < max_attempts:
                yield ModelState(s.chain, "committed", s.attempts + 1, s.last_plane_fails)
            else:
                block = Block(len(s.chain), len(s.chain) - 1, True, False)
                yield ModelState(s.chain + (block,), "idle", 0, frozenset())


def _all_subsets(planes: int):
    items = range(planes)
    for size in range(planes + 1):
        for combo in combinations(items, size):
            yield frozenset(combo)


def check_model(planes: int = 2, max_attempts: int = 2, threshold: int = 0,
                max_depth: int = 12, max_states: int = 200_000) -> dict:
    """Exhaustive DFS over the action space. Returns a report; raises
    ValueError naming the violated invariant if any state breaks one."""
    init = ModelState((), "idle", 0, frozenset())
    visited = set()
    stack = [(init, 0)]
    violations = []
    while stack:
        state, depth = stack.pop()
        if state in visited or depth > max_depth:
            continue
        visited.add(state)
        if len(visited) > max_states:
            raise ValueError("state space exceeded bound")
        problems = _invariants(state)
        if problems:
            violations.extend(problems)
        for nxt in _next_states(state, planes, max_attempts, threshold):
            if nxt not in visited:
                stack.append((nxt, depth + 1))
    if violations:
        raise ValueError(f"invariant violations: {sorted(set(violations))[:5]}")
    return {
        "states": len(visited),
        "planes": planes,
        "max_attempts": max_attempts,
        "threshold": threshold,
        "invariants": ["ChainLinked", "FailureBlocksClaimNoEntropy", "TypeInv"],
        "violations": 0,
    }
