"""Real EVM adapter (Base Sepolia for the academic prototype, any local node for tests).

Same methods as SimulatedChain. Talks to the three contracts in chain/contracts:
  CarbonCredit (ERC-1155, registry-attested tokenization, lock, retire/burn), RetirementCertificate (ERC-5192), ReconciliationAnchor.

The registry attestation is signed by ATTESTOR_PRIVATE_KEY. In this prototype that key stands in for the registry's API signer:
the (mock) registry says "these serials are in custody", and the contract refuses to mint beyond that number.
TESTNET AND DUMMY DATA ONLY. Keys in .env or deployment files must be throwaway keys.
"""
import json
import os
import threading
from pathlib import Path

from eth_account import Account
from eth_account.messages import encode_typed_data
from web3 import Web3
from web3.logs import DISCARD

from .chain import ChainTx

ROOT = Path(__file__).resolve().parent.parent / "chain"


class ChainError(RuntimeError):
    pass


def _abi(name):
    return json.loads((ROOT / "artifacts" / f"{name}.json").read_text())["abi"]


class Web3Chain:
    def __init__(self, rpc_url, deployment: dict, operator_key: str, attestor_key: str):
        self.w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 60}))
        if not self.w3.is_connected():
            raise ChainError(f"cannot reach RPC {rpc_url}")
        self.operator = Account.from_key(operator_key)
        self.attestor = Account.from_key(attestor_key)
        self.chain_id = int(deployment["chainId"])
        if self.w3.eth.chain_id != self.chain_id:
            raise ChainError(f"RPC is chain {self.w3.eth.chain_id}, deployment says {self.chain_id}")
        self.name = deployment.get("name", f"chain {self.chain_id}")[:40]
        self.explorer_url = deployment.get("explorer")
        self.is_testnet = True
        c = deployment["contracts"]
        self.credit_address, self.cert_address, self.anchor_address = c["credit"], c["certificate"], c["anchor"]
        self.credit = self.w3.eth.contract(address=self.credit_address, abi=_abi("CarbonCredit"))
        self.cert = self.w3.eth.contract(address=self.cert_address, abi=_abi("RetirementCertificate"))
        self.anchor_c = self.w3.eth.contract(address=self.anchor_address, abi=_abi("ReconciliationAnchor"))
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls):
        dep = json.loads(Path(os.environ["CHAIN_DEPLOYMENT"]).read_text())
        return cls(os.environ.get("CHAIN_RPC_URL", dep.get("rpc", "http://127.0.0.1:8545")), dep,
                   os.environ["OPERATOR_PRIVATE_KEY"], os.environ["ATTESTOR_PRIVATE_KEY"])

    # ---- helpers ----
    def tx_url(self, tx_hash: str):
        return f"{self.explorer_url}/tx/{tx_hash}" if self.explorer_url else None

    @staticmethod
    def _oid(order_id) -> bytes:
        return Web3.keccak(text=str(order_id))

    def _send(self, fn):
        """Sign and send one transaction, wait for the receipt. Serialised so the operator nonce stays in order."""
        with self._lock:
            nonce = self.w3.eth.get_transaction_count(self.operator.address, "pending")
            tx = fn.build_transaction({"from": self.operator.address, "nonce": nonce, "chainId": self.chain_id})
            signed = self.operator.sign_transaction(tx)
            h = self.w3.eth.send_raw_transaction(signed.raw_transaction)
            rc = self.w3.eth.wait_for_transaction_receipt(h, timeout=180)
        if rc["status"] != 1:
            raise ChainError(f"transaction reverted: {Web3.to_hex(h)}")
        return rc

    @staticmethod
    def _tx(rc) -> ChainTx:
        return ChainTx(hash=Web3.to_hex(rc["transactionHash"]), block=int(rc["blockNumber"]))

    # ---- same interface as SimulatedChain ----
    def mint(self, token_id, units, meta=None) -> ChainTx:
        meta = meta or {}
        a = {"id": int(token_id), "registry": meta.get("registry", "MockRegistry"), "projectId": meta.get("project_id", ""),
             "vintage": int(meta.get("vintage", 0)), "serialFrom": meta.get("serial_from", ""), "serialTo": meta.get("serial_to", ""),
             "custodyUnits": int(units), "nonce": int.from_bytes(os.urandom(8), "big"),
             "consentRef": meta.get("consent_ref", "")}
        types = {"Custody": [{"name": "id", "type": "uint256"}, {"name": "registry", "type": "string"}, {"name": "projectId", "type": "string"},
                             {"name": "vintage", "type": "uint16"}, {"name": "serialFrom", "type": "string"}, {"name": "serialTo", "type": "string"},
                             {"name": "custodyUnits", "type": "uint256"}, {"name": "nonce", "type": "uint256"}, {"name": "consentRef", "type": "string"}]}
        domain = {"name": "CarbonStackCredit", "version": "1", "chainId": self.chain_id, "verifyingContract": self.credit_address}
        sig = self.attestor.sign_message(encode_typed_data(domain_data=domain, message_types=types, message_data=a)).signature
        tup = (a["id"], a["registry"], a["projectId"], a["vintage"], a["serialFrom"], a["serialTo"], a["custodyUnits"], a["nonce"], a["consentRef"])
        return self._tx(self._send(self.credit.functions.tokenize(tup, int(units), sig)))

    def lock(self, token_id, order_id, units) -> ChainTx:
        return self._tx(self._send(self.credit.functions.lock(int(token_id), self._oid(order_id), int(units))))

    def unlock(self, token_id, order_id, units) -> ChainTx:
        return self._tx(self._send(self.credit.functions.unlock(int(token_id), self._oid(order_id), int(units))))

    def burn(self, token_id, order_id, units, registry_ref=None) -> ChainTx:
        return self._tx(self._send(self.credit.functions.retire(int(token_id), self._oid(order_id), int(units), registry_ref or "")))

    def issue_certificate(self, order_id, beneficiary, pdf_sha256, registry_ref=None):
        rc = self._send(self.cert.functions.issue(self.operator.address, self._oid(order_id), beneficiary,
                                                  bytes.fromhex(pdf_sha256), registry_ref or ""))
        ev = self.cert.events.CertificateIssued().process_receipt(rc, errors=DISCARD)[0]
        return str(ev["args"]["tokenId"]), self._tx(rc)

    def anchor(self, merkle_root: str, mismatches: int = 0) -> ChainTx:
        root = bytes.fromhex(merkle_root[2:] if merkle_root.startswith("0x") else merkle_root)
        return self._tx(self._send(self.anchor_c.functions.anchor(root, int(mismatches))))

    # ---- read side, used by the UI and by reconciliation ----
    def live_supply(self, token_id) -> int:
        return self.credit.functions.liveSupply(int(token_id)).call()

    def series(self, token_id) -> dict:
        s = self.credit.functions.series(int(token_id)).call()
        keys = ("registry", "projectId", "vintage", "serialFrom", "serialTo", "custodyUnits", "minted", "burned", "exists", "consentRef")
        return dict(zip(keys, s))
