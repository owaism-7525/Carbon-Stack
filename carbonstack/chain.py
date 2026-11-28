"""Simulated chain adapter. Same shape a real adapter (web3.py against Polygon Amoy) would have.

Nothing here touches a blockchain. Hashes are prefixed 'sim:' so they cannot be mistaken for real ones.
"""
import hashlib
import json
import threading
from dataclasses import dataclass


@dataclass
class ChainTx:
    hash: str
    block: int


class SimulatedChain:
    name = "simulated (not a real chain)"
    chain_id = 31337
    explorer_url = None
    credit_address = "sim:erc1155-credit-registry"
    is_testnet = True

    def __init__(self):
        self._block = 0
        self._lock = threading.Lock()
        self.log: list[dict] = []

    def _tx(self, kind: str, **payload) -> ChainTx:
        with self._lock:
            self._block += 1
            body = {"kind": kind, "block": self._block, **payload}
            self.log.append(body)
            digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
            return ChainTx(hash=f"sim:{digest}", block=self._block)

    def mint(self, token_id: str, units: int, meta: dict | None = None) -> ChainTx:
        return self._tx("mint", token_id=token_id, units=units)

    def receive(self, token_id: str, units: int, meta: dict | None = None) -> ChainTx:
        """Route B: the registry issued these tokens; the platform only records receiving them. Not a platform mint."""
        return self._tx("registry_issue", token_id=token_id, units=units)

    def lock(self, token_id: str, order_id, units: int) -> ChainTx:
        return self._tx("lock", token_id=token_id, order_id=str(order_id), units=units)

    def unlock(self, token_id: str, order_id, units: int) -> ChainTx:
        return self._tx("unlock", token_id=token_id, order_id=str(order_id), units=units)

    def burn(self, token_id: str, order_id, units: int, registry_ref: str | None = None) -> ChainTx:
        return self._tx("burn", token_id=token_id, order_id=str(order_id), units=units)

    def issue_certificate(self, order_id, beneficiary: str, pdf_sha256: str, registry_ref: str | None = None) -> tuple[str, ChainTx]:
        tx = self._tx("certificate", order_id=str(order_id), beneficiary=beneficiary, pdf=pdf_sha256)
        token_id = str(int(tx.hash[4:20], 16))
        return token_id, tx

    def anchor(self, merkle_root: str, mismatches: int = 0) -> ChainTx:
        return self._tx("anchor", root=merkle_root)


def make_chain():
    """CHAIN=simulated (default) or CHAIN=web3 with CHAIN_DEPLOYMENT, CHAIN_RPC_URL, OPERATOR_PRIVATE_KEY, ATTESTOR_PRIVATE_KEY."""
    import os
    if os.environ.get("CHAIN", "simulated") == "simulated":
        return SimulatedChain()
    from .chain_web3 import Web3Chain
    return Web3Chain.from_env()
