"""Minimal node: mine and verify from the command line.

Single binary, file-backed state, JSON-RPC later — no gossip until the
chain is honest alone.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List

from .committee import make_beacon
from .chain import Chain, Tx

STATE_DIR = os.environ.get("QBEACON_STATE", "chainstate")


def _load_or_genesis(backend_name: str, **kwargs) -> Chain:
    path = os.path.join(STATE_DIR, "chain.json")
    if os.path.exists(path):
        with open(path) as fh:
            raw = json.load(fh)
        return _chain_from_json(raw)
    backend = make_beacon(backend_name, **kwargs)
    chain = Chain.genesis(backend)
    _save(chain)
    return chain


def _chain_from_json(raw: List[dict]) -> Chain:
    from .beacon import Preparation
    from .chain import Block

    blocks: List[Block] = []
    for entry in raw:
        prep = Preparation(
            salt=bytes.fromhex(entry["salt"]),
            serial=entry["serial"],
            commitment=bytes.fromhex(entry["commitment"]),
            backend=entry["backend"],
        )
        blocks.append(
            Block(
                height=entry["height"],
                prev_hash=bytes.fromhex(entry["prev_hash"]),
                preparation=prep,
                outcome=bytes.fromhex(entry["outcome"]),
                beacon=bytes.fromhex(entry["beacon"]),
                miner=entry["miner"],
                transactions=[
                    Tx(
                        txid=bytes.fromhex(tx["txid"]),
                        sender=tx["sender"],
                        receiver=tx["receiver"],
                        amount=tx["amount"],
                    )
                    for tx in entry["txs"]
                ],
                backend=entry["backend"],
                honest_entropy=entry["honest_entropy"],
                failure=entry.get("failure", False),
                failure_reason=entry.get("failure_reason", ""),
            )
        )
    first = blocks[0]
    chain = Chain(backend_name=first.backend, honest_entropy=first.honest_entropy)
    chain.blocks = blocks
    return chain


def _save(chain: Chain) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(os.path.join(STATE_DIR, "chain.json"), "w") as fh:
        fh.write(chain.to_json())


def cmd_mine(args: argparse.Namespace) -> int:
    kwargs = {"readout_delay_seconds": args.delay}
    if args.backend == "committee":
        kwargs["members"] = [v.strip() for v in args.validators.split(",") if v.strip()]
    chain = _load_or_genesis(args.backend, **kwargs)
    backend = make_beacon(args.backend, **kwargs)
    for i in range(args.blocks):
        txs: List[Tx] = []
        if i == 0 and args.tx:
            sender, receiver, amount = args.tx.split(":")
            txs.append(Tx(txid=os.urandom(16), sender=sender, receiver=receiver, amount=int(amount)))
        try:
            block = chain.mine_block(backend, args.miner, txs)
        except Exception as exc:
            from .committee import HonestDisagreement

            if not isinstance(exc, HonestDisagreement):
                raise
            print(f"round failed honestly: {exc}", file=sys.stderr)
            block = chain.mine_failure_block(backend, str(exc)[:200])
            print(
                f"block {block.height}  FAILURE RECORDED  backend={block.backend}"
            )
            _save(chain)
            continue
        print(
            f"block {block.height}  beacon={block.beacon.hex()[:16]}…  "
            f"backend={block.backend}  honest_entropy={block.honest_entropy}"
        )
        _save(chain)
    problems = chain.verify()
    if problems:
        for problem in problems:
            print(f"PROBLEM: {problem}", file=sys.stderr)
        return 1
    print(f"chain verified: {len(chain.blocks)} blocks, tip {chain.tip.hash.hex()[:16]}…")
    return 0


def cmd_verify(_args: argparse.Namespace) -> int:
    path = os.path.join(STATE_DIR, "chain.json")
    if not os.path.exists(path):
        print("no chainstate found; mine first", file=sys.stderr)
        return 1
    with open(path) as fh:
        chain = _chain_from_json(json.load(fh))
    problems = chain.verify()
    if problems:
        for problem in problems:
            print(f"PROBLEM: {problem}", file=sys.stderr)
        return 1
    print(f"chain verified: {len(chain.blocks)} blocks, tip {chain.tip.hash.hex()[:16]}…")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="qbeacon")
    sub = parser.add_subparsers(dest="command", required=True)

    p_mine = sub.add_parser("mine", help="mine blocks on the local chain")
    p_mine.add_argument("--blocks", type=int, default=1)
    p_mine.add_argument("--miner", default="local-miner")
    p_mine.add_argument("--backend", default="emulated", choices=["classical", "emulated", "qccd", "selene", "committee", "qpu"])
    p_mine.add_argument("--delay", type=float, default=0.0, help="honest readout delay (seconds)")
    p_mine.add_argument("--tx", default="", help="one tx as sender:receiver:amount")
    p_mine.add_argument("--validators", default="", help="committee members, comma-separated (backend=committee)")
    p_mine.set_defaults(func=cmd_mine)

    p_verify = sub.add_parser("verify", help="walk the whole chain and report")
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
