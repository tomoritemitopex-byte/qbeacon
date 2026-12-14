"""Chain core: blocks binding prev_hash + beacon + tx_root.

Invariants (property-tested in tests/):
  - the hash chain never breaks
  - a beacon binds to its commitment (salt + serial + outcome)
  - one read per commitment; no reveal before readout completes
  - no double-spend inside a chain
  - blocks are honest about which backend produced their entropy
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .beacon import (
    Beacon,
    BeaconError,
    Preparation,
    await_readout,
    beacon_of,
    commitment_of,
)

PROTOCOL = "qbeacon-chain-v1"


def _h(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


@dataclass(frozen=True)
class Tx:
    txid: bytes
    sender: str
    receiver: str
    amount: int

    def to_bytes(self) -> bytes:
        return (
            self.txid
            + self.sender.encode()
            + b">"
            + self.receiver.encode()
            + b":"
            + str(self.amount).encode()
        )


@dataclass
class Block:
    height: int
    prev_hash: bytes
    preparation: Preparation
    outcome: bytes
    beacon: bytes
    miner: str
    transactions: List[Tx]
    backend: str
    honest_entropy: bool
    timestamp: Optional[float] = None
    failure: bool = False
    failure_reason: str = ""

    def header_bytes(self) -> bytes:
        if self.failure:
            return (
                PROTOCOL.encode()
                + b"||FAILURE||"
                + str(self.height).encode()
                + b"||"
                + self.prev_hash
                + b"||"
                + self.failure_reason.encode()
            )
        return (
            PROTOCOL.encode()
            + b"||"
            + str(self.height).encode()
            + b"||"
            + self.prev_hash
            + b"||"
            + self.preparation.commitment
            + b"||"
            + self.beacon
            + b"||"
            + self.miner.encode()
            + b"||"
            + b";".join(tx.to_bytes() for tx in self.transactions)
        )

    @property
    def hash(self) -> bytes:
        return _h(self.header_bytes())

    def to_dict(self) -> dict:
        entry = {
            "height": self.height,
            "prev_hash": self.prev_hash.hex(),
            "salt": self.preparation.salt.hex(),
            "serial": self.preparation.serial,
            "commitment": self.preparation.commitment.hex(),
            "outcome": self.outcome.hex(),
            "beacon": self.beacon.hex(),
            "miner": self.miner,
            "txs": [
                {
                    "txid": tx.txid.hex(),
                    "sender": tx.sender,
                    "receiver": tx.receiver,
                    "amount": tx.amount,
                }
                for tx in self.transactions
            ],
            "backend": self.backend,
            "honest_entropy": self.honest_entropy,
            "hash": self.hash.hex(),
        }
        if self.failure:
            entry["failure"] = True
            entry["failure_reason"] = self.failure_reason
        return entry


class ChainError(Exception):
    pass


class InvalidBeacon(ChainError):
    pass


class DoubleSpend(ChainError):
    pass


class BrokenLink(ChainError):
    pass


@dataclass
class Chain:
    backend_name: str
    honest_entropy: bool
    blocks: List[Block] = field(default_factory=list)
    spent_txids: Dict[bytes, int] = field(default_factory=dict)

    @classmethod
    def genesis(cls, backend: Beacon) -> "Chain":
        chain = cls(backend_name=backend.name, honest_entropy=backend.honest_entropy)
        salt = _h(b"genesis-salt")
        state = backend.prepare(salt, 0)
        outcome = await_readout(state) if backend.name != "qpu" else None
        block = Block(
            height=0,
            prev_hash=b"\x00" * 32,
            preparation=state.preparation,
            outcome=outcome,
            beacon=beacon_of(outcome, salt, 0) if outcome else b"\x00" * 32,
            miner="genesis",
            transactions=[],
            backend=backend.name,
            honest_entropy=backend.honest_entropy,
        )
        chain.blocks.append(block)
        return chain

    @property
    def tip(self) -> Block:
        return self.blocks[-1]

    def mine_block(
        self, backend: Beacon, miner: str, transactions: List[Tx]
    ) -> Block:
        seen = set()
        for tx in transactions:
            if tx.txid in seen or tx.txid in self.spent_txids:
                raise DoubleSpend(f"tx {tx.txid.hex()} double-spends")
            seen.add(tx.txid)
        serial = self.tip.height + 1
        salt = _h(self.tip.hash + miner.encode() + serial.to_bytes(8, "big"))
        state = backend.prepare(salt, serial)
        outcome = await_readout(state)
        block = Block(
            height=serial,
            prev_hash=self.tip.hash,
            preparation=state.preparation,
            outcome=outcome,
            beacon=beacon_of(outcome, salt, serial),
            miner=miner,
            transactions=list(transactions),
            backend=backend.name,
            honest_entropy=backend.honest_entropy,
        )
        self.validate_block(block)
        self.blocks.append(block)
        for tx in transactions:
            self.spent_txids[tx.txid] = serial
        return block

    def mine_failure_block(self, backend: Beacon, reason: str) -> Block:
        """Record an honest device fault on-chain (open question c).

        A failure block carries no entropy claim and no transactions —
        it links the chain, names the fault, and lets the next round
        start fresh. The chain survives what the device did not."""
        if backend.name != self.backend_name:
            raise ChainError(
                f"backend mismatch: chain is {self.backend_name}, block says {backend.name}"
            )
        block = Block(
            height=self.tip.height + 1,
            prev_hash=self.tip.hash,
            preparation=self.tip.preparation,
            outcome=b"",
            beacon=_h(b"failure||" + self.tip.hash + reason.encode()),
            miner="committee",
            transactions=[],
            backend=backend.name,
            honest_entropy=backend.honest_entropy,
            failure=True,
            failure_reason=reason,
        )
        self.blocks.append(block)
        return block

    def validate_block(self, block: Block) -> None:
        if block.backend != self.backend_name:
            raise ChainError(
                f"backend mismatch: chain is {self.backend_name}, block says {block.backend}"
            )
        if block.honest_entropy != self.honest_entropy:
            raise ChainError("honest_entropy flag mismatch")
        if block.prev_hash != self.tip.hash:
            raise BrokenLink(f"block {block.height} does not extend the tip")
        if block.height != self.tip.height + 1:
            raise BrokenLink(f"height {block.height} != {self.tip.height + 1}")
        if block.failure:
            if block.transactions:
                raise ChainError("failure blocks carry no transactions")
            expected = _h(b"failure||" + block.prev_hash + block.failure_reason.encode())
            if block.beacon != expected:
                raise InvalidBeacon("failure marker does not bind the fault")
            return
        expected_commitment = commitment_of(block.preparation.salt, block.preparation.serial)
        if block.preparation.commitment != expected_commitment:
            raise InvalidBeacon("commitment does not bind salt + serial")
        expected_beacon = beacon_of(block.outcome, block.preparation.salt, block.preparation.serial)
        if block.beacon != expected_beacon:
            raise InvalidBeacon("beacon does not bind outcome + salt + serial")

    def verify(self) -> List[str]:
        """Full walk. Returns a list of problems; empty list means honest."""
        problems: List[str] = []
        for i, block in enumerate(self.blocks):
            if i == 0:
                if block.height != 0 or block.prev_hash != b"\x00" * 32:
                    problems.append("genesis malformed")
                continue
            try:
                if block.prev_hash != self.blocks[i - 1].hash:
                    raise BrokenLink(f"block {block.height} does not link to its parent")
                if block.height != self.blocks[i - 1].height + 1:
                    raise BrokenLink(f"block {block.height}: height gap")
                if block.failure:
                    if block.transactions:
                        raise ChainError(f"block {block.height}: failure block carries txs")
                    expected = _h(
                        b"failure||" + block.prev_hash + block.failure_reason.encode()
                    )
                    if block.beacon != expected:
                        raise InvalidBeacon(f"block {block.height}: unbound failure marker")
                    continue
                expected_commitment = commitment_of(block.preparation.salt, block.preparation.serial)
                if block.preparation.commitment != expected_commitment:
                    raise InvalidBeacon(f"block {block.height}: commitment unbound")
                expected_beacon = beacon_of(block.outcome, block.preparation.salt, block.preparation.serial)
                if block.beacon != expected_beacon:
                    raise InvalidBeacon(f"block {block.height}: beacon unbound")
            except ChainError as exc:
                problems.append(str(exc))
        spent: Dict[bytes, int] = {}
        for block in self.blocks:
            for tx in block.transactions:
                if tx.txid in spent:
                    problems.append(
                        f"tx {tx.txid.hex()} spent in blocks {spent[tx.txid]} and {block.height}"
                    )
                spent[tx.txid] = block.height
        return problems

    def to_json(self) -> str:
        return json.dumps([b.to_dict() for b in self.blocks], indent=2)
