"""The token lane against a REAL EVM node (local hardhat) instead of the simulator.
Skips when chain/node_modules is missing. Proves the settlement code drives the real contracts."""
import json
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from carbonstack import config, seed, settlement
from carbonstack.chain_web3 import Web3Chain
from carbonstack.db import tx, truncate_all
from carbonstack.registry import MockRegistry
from carbonstack.settlement import Ctx
from tests.conftest import place_order, q1, statuses

CHAIN_DIR = Path(__file__).resolve().parent.parent / "chain"
pytestmark = pytest.mark.skipif(not (CHAIN_DIR / "node_modules").exists() or not shutil.which("node"), reason="chain/ dependencies not installed")


def _rpc_up():
    try:
        req = urllib.request.Request("http://127.0.0.1:8545", data=b'{"jsonrpc":"2.0","method":"eth_chainId","params":[],"id":1}', headers={"content-type": "application/json"})
        return urllib.request.urlopen(req, timeout=2).status == 200
    except Exception:
        return False


@pytest.fixture(scope="module")
def node():
    subprocess.run(["node", "scripts/compile.js"], cwd=CHAIN_DIR, check=True, capture_output=True)
    proc = None
    if not _rpc_up():
        proc = subprocess.Popen(["npx", "hardhat", "node", "--port", "8545"], cwd=CHAIN_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            if _rpc_up():
                break
            time.sleep(0.5)
    subprocess.run(["node", "scripts/deploy.js", "local"], cwd=CHAIN_DIR, check=True, capture_output=True)
    yield json.loads((CHAIN_DIR / "deployments" / "local.json").read_text())
    if proc:
        proc.terminate()


@pytest.fixture
def real_world(node, tmp_path):
    config.CERT_DIR = tmp_path / "certs"
    env = dict(l.split("=", 1) for l in (CHAIN_DIR / "deployments" / "local.env").read_text().splitlines() if "=" in l and not l.startswith("#"))
    chain = Web3Chain("http://127.0.0.1:8545", node, env["OPERATOR_PRIVATE_KEY"], env["ATTESTOR_PRIVATE_KEY"])
    registry = MockRegistry()
    with tx() as conn:
        truncate_all(conn)
        ids = seed.seed(conn, registry, chain)
    return SimpleNamespace(ids=ids, registry=registry, chain=chain, ctx=Ctx(registry, chain))


def _series(world):
    return q1("SELECT * FROM token_series ORDER BY id LIMIT 1")


def test_seed_tokenized_on_chain_within_registry_custody(real_world):
    s = _series(real_world)
    on = real_world.chain.series(s["token_id"])
    assert on["exists"] and on["minted"] == 5000 and on["custodyUnits"] == 5000
    assert on["consentRef"] == "SANDBOX-CONSENT-001"                       # the registry consent is recorded on-chain
    assert s["contract_address"] == real_world.chain.credit_address
    assert s["minted_units"] == 5000


def test_token_lane_order_locks_retires_burns_and_certifies_on_chain(real_world):
    s = _series(real_world)
    o, _ = place_order(real_world, "forest", 10)
    assert settlement.settle(o["id"], real_world.ctx) == {"status": "released", "halted": False}
    assert "burned" in statuses(o["id"])

    assert real_world.chain.live_supply(s["token_id"]) == 4990              # 10 tokens burned on chain
    assert real_world.chain.series(s["token_id"])["burned"] == 10
    cert = q1("SELECT * FROM certificates WHERE order_id = %s", (o["id"],))
    assert cert["tx_hash"].startswith("0x") and len(cert["tx_hash"]) == 66   # a real transaction hash, not sim:
    on_cert = real_world.chain.cert.functions.certificate(int(cert["soulbound_token_id"])).call()
    assert on_cert[1] == "Acme GmbH"
    assert on_cert[3].startswith("MOCK") or len(on_cert[3]) > 0              # registry retirement reference stored on chain
    assert bytes(on_cert[2]).hex() == cert["pdf_sha256"]


def test_registry_rejection_unlocks_tokens_on_chain(real_world):
    s = _series(real_world)
    real_world.registry.fail_next("reject")
    o, _ = place_order(real_world, "forest", 3)
    settlement.settle(o["id"], real_world.ctx)
    assert real_world.chain.live_supply(s["token_id"]) == 5000               # nothing burned
    treasury = real_world.chain.credit.functions.balanceOf(real_world.chain.operator.address, int(s["token_id"])).call()
    assert treasury == 5000                                                  # locked tokens went back to the treasury


def test_reconciliation_root_is_anchored_on_chain(real_world):
    from carbonstack import reconcile
    with tx() as conn:
        rec = reconcile.run(conn, real_world.ctx)
    assert rec["anchor_tx_hash"].startswith("0x")
    assert real_world.chain.anchor_c.functions.count().call() >= 1
