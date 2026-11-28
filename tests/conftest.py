"""Test fixtures. Uses TEST_DATABASE_URL if set, otherwise starts a throwaway local Postgres cluster."""
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

from carbonstack import config, market, seed
from carbonstack.chain import SimulatedChain
from carbonstack.db import all_, init_schema, one, truncate_all, tx
from carbonstack.registry import MockRegistry
from carbonstack.settlement import Ctx

PG_BIN = next(iter(sorted(Path("/usr/lib/postgresql").glob("*/bin"))), None)
CLUSTER = Path("/tmp/carbonstack-test-pg")
PORT = 5546


@pytest.fixture(scope="session", autouse=True)
def database():
    url = os.environ.get("TEST_DATABASE_URL")
    started = False
    if not url:
        if PG_BIN is None:
            pytest.skip("no PostgreSQL available; set TEST_DATABASE_URL")
        shutil.rmtree(CLUSTER, ignore_errors=True)
        CLUSTER.mkdir()
        shutil.chown(CLUSTER, "postgres")
        run = lambda cmd: subprocess.run(["su", "postgres", "-c", cmd], check=True, capture_output=True)
        run(f"{PG_BIN}/initdb -D {CLUSTER}/data --auth=trust")
        run(f"{PG_BIN}/pg_ctl -D {CLUSTER}/data -o '-p {PORT} -c listen_addresses=localhost -k {CLUSTER}' "
            f"-l {CLUSTER}/log -w start")
        started = True
        admin_url = f"postgresql://postgres@localhost:{PORT}/postgres"
        with psycopg.connect(admin_url, autocommit=True) as c:
            c.execute("CREATE DATABASE carbonstack_test")
        url = f"postgresql://postgres@localhost:{PORT}/carbonstack_test"
    config.DATABASE_URL = url
    with tx() as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        init_schema(conn)
    yield url
    if started:
        subprocess.run(["su", "postgres", "-c", f"{PG_BIN}/pg_ctl -D {CLUSTER}/data stop -m fast"], capture_output=True)


@pytest.fixture
def world(tmp_path):
    config.CERT_DIR = tmp_path / "certs"
    registry, chain = MockRegistry(), SimulatedChain()
    with tx() as conn:
        truncate_all(conn)
        ids = seed.seed(conn, registry, chain)
    return SimpleNamespace(ids=ids, registry=registry, chain=chain, ctx=Ctx(registry, chain))


def place_order(world, listing="rice", qty=1, beneficiary="Acme GmbH", buyer="buyer", key=None, pay=True):
    """Quote, order and (optionally) pay. Does not settle."""
    org = world.ids[buyer]
    with tx() as conn:
        q = market.create_quote(conn, org, world.ids[listing]["listing_id"], qty)
    with tx() as conn:
        o = market.create_order(conn, q["quote_id"], org, beneficiary, "Scope 3 offset", key or uuid.uuid4().hex)
    if pay:
        with tx() as conn:
            market.pay_order(conn, o["id"], org, "card")
    return o, q


def statuses(order_id) -> list[str]:
    with tx() as conn:
        return [r["to_status"] for r in all_(conn, "SELECT to_status::text AS to_status FROM order_events WHERE order_id = %s ORDER BY id", (order_id,))]


def trial(order_id=None) -> dict:
    from carbonstack import ledger
    with tx() as conn:
        return {r["code"]: r for r in ledger.trial_balance(conn)}


def q1(sql, params=()):
    with tx() as conn:
        return one(conn, sql, params)
