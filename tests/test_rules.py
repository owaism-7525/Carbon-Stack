"""Rules the database and the market layer enforce on their own, plus concurrency and reconciliation."""
import threading
import uuid
from decimal import Decimal

import psycopg
import pytest

from carbonstack import market, reconcile, settlement
from carbonstack.db import all_, tx
from tests.conftest import place_order, q1, trial


# ------------------------------------------------------------ database rules
def test_direct_status_update_is_rejected(world):
    o, _ = place_order(world, "rice", 1, pay=False)
    with pytest.raises(psycopg.Error):
        with tx() as conn:
            conn.execute("UPDATE orders SET status = 'released' WHERE id = %s", (o["id"],))


def test_illegal_transition_is_rejected(world):
    o, _ = place_order(world, "rice", 1, pay=False)
    with pytest.raises(psycopg.Error):
        with tx() as conn:
            conn.execute("SELECT transition_order(%s, 'released', 'test', '{}'::jsonb)", (o["id"],))
    assert q1("SELECT status::text AS s FROM orders WHERE id = %s", (o["id"],))["s"] == "created"


def test_unbalanced_journal_entry_cannot_commit(world):
    with pytest.raises(psycopg.Error):
        with tx() as conn:
            from carbonstack import ledger
            acc = ledger.account(conn, "PLATFORM:CASH_PSP")
            eid = uuid.uuid4()
            conn.execute("INSERT INTO journal_entries (id, description) VALUES (%s, 'bad')", (eid,))
            conn.execute("INSERT INTO journal_lines (id, entry_id, account_id, debit, credit) VALUES (%s, %s, %s, 10, 0)",
                         (uuid.uuid4(), eid, acc))
    assert q1("SELECT COUNT(*) AS n FROM journal_entries WHERE description = 'bad'")["n"] == 0


def test_line_cannot_be_both_debit_and_credit(world):
    with pytest.raises(psycopg.Error):
        with tx() as conn:
            from carbonstack import ledger
            acc = ledger.account(conn, "PLATFORM:CASH_PSP")
            eid = uuid.uuid4()
            conn.execute("INSERT INTO journal_entries (id, description) VALUES (%s, 'both')", (eid,))
            conn.execute("INSERT INTO journal_lines (id, entry_id, account_id, debit, credit) VALUES (%s, %s, %s, 5, 5)",
                         (uuid.uuid4(), eid, acc))


@pytest.mark.parametrize("table", ["order_events", "audit_logs", "journal_entries", "journal_lines"])
def test_append_only_tables_reject_update_and_delete(world, table):
    o, _ = place_order(world, "rice", 1)
    settlement.settle(o["id"], world.ctx)
    with tx() as conn:                                            # audit_logs is only written on manual review
        conn.execute("INSERT INTO audit_logs (action, entity_type, entity_id, detail) VALUES ('t', 'order', %s, '{}'::jsonb)", (o["id"],))
    for stmt in (f"UPDATE {table} SET id = id", f"DELETE FROM {table}"):
        with pytest.raises(psycopg.Error):
            with tx() as conn:
                conn.execute(stmt)


# ------------------------------------------------------------ market validation
def test_fractional_tonnes_rejected(world):
    with pytest.raises(market.Invalid):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], Decimal("1.5"))


def test_unverified_buyer_rejected(world):
    with pytest.raises(market.Invalid, match="KYC"):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer_unverified"], world.ids["rice"]["listing_id"], 1)


def test_cannot_buy_more_than_available(world):
    with pytest.raises(market.InsufficientInventory):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["forest"]["listing_id"], 5001)


def test_frozen_batch_cannot_be_quoted(world):
    with tx() as conn:
        conn.execute("INSERT INTO freezes (id, batch_id, reason, created_by) VALUES (gen_random_uuid(), %s, 'notice', %s)",
                     (world.ids["rice"]["batch_id"], world.ids["admin_user"]))
    with pytest.raises(market.Invalid, match="frozen"):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], 1)


def test_token_lane_blocked_without_registry_consent(world):
    with tx() as conn:
        conn.execute("UPDATE registries SET consent_status = 'none' WHERE id = %s", (world.ids["registry_a"],))
    with pytest.raises(market.Invalid, match="consent"):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["forest"]["listing_id"], 1)


def test_blank_beneficiary_rejected(world):
    with tx() as conn:
        q = market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], 1)
    with pytest.raises(market.Invalid):
        with tx() as conn:
            market.create_order(conn, q["quote_id"], world.ids["buyer"], "   ", None, "k1")


def test_same_idempotency_key_returns_same_order_and_reserves_once(world):
    org = world.ids["buyer"]
    with tx() as conn:
        q = market.create_quote(conn, org, world.ids["rice"]["listing_id"], 2)
    with tx() as conn:
        a = market.create_order(conn, q["quote_id"], org, "Acme", None, "same-key")
    with tx() as conn:
        b = market.create_order(conn, q["quote_id"], org, "Acme", None, "same-key")
    assert a["id"] == b["id"] and b.get("replayed")
    assert q1("SELECT COUNT(*) AS n FROM serial_allocations")["n"] == 1
    assert q1("SELECT available_t FROM listings WHERE id = %s", (world.ids["rice"]["listing_id"],))["available_t"] == 46712


def test_idempotency_key_reuse_for_different_request_conflicts(world):
    org = world.ids["buyer"]
    with tx() as conn:
        q1_ = market.create_quote(conn, org, world.ids["rice"]["listing_id"], 1)
        q2_ = market.create_quote(conn, org, world.ids["rice"]["listing_id"], 1)
    with tx() as conn:
        market.create_order(conn, q1_["quote_id"], org, "Acme", None, "key-x")
    with pytest.raises(market.Conflict):
        with tx() as conn:
            market.create_order(conn, q2_["quote_id"], org, "Acme", None, "key-x")


def test_expired_unpaid_orders_release_their_serials(world):
    o, _ = place_order(world, "rice", 5, pay=False)
    with tx() as conn:
        conn.execute("UPDATE quotes SET expires_at = now() - interval '1 minute' WHERE id = %s", (o["quote_id"],))
    with tx() as conn:
        assert market.expire_stale_orders(conn) == [o["id"]]
    assert q1("SELECT available_t FROM listings WHERE id = %s", (world.ids["rice"]["listing_id"],))["available_t"] == 46714
    assert q1("SELECT status::text AS s FROM orders WHERE id = %s", (o["id"],))["s"] == "failed"


def test_cannot_pay_twice(world):
    o, _ = place_order(world, "rice", 1)
    with pytest.raises(market.Conflict):
        with tx() as conn:
            market.pay_order(conn, o["id"], world.ids["buyer"], "card")


# ------------------------------------------------------------ concurrency
def test_two_buyers_racing_for_the_last_tonne_exactly_one_wins(world):
    lid = world.ids["rice"]["listing_id"]
    with tx() as conn:
        conn.execute("UPDATE listings SET available_t = 1 WHERE id = %s", (lid,))
        q_a = market.create_quote(conn, world.ids["buyer"], lid, 1)
        q_b = market.create_quote(conn, world.ids["buyer2"], lid, 1)
    results, barrier = [], threading.Barrier(2)

    def attempt(quote, org, key):
        barrier.wait()
        try:
            with tx() as conn:
                market.create_order(conn, quote["quote_id"], org, "X", None, key)
            results.append("ok")
        except market.MarketError as e:
            results.append(type(e).__name__)

    ts = [threading.Thread(target=attempt, args=(q_a, world.ids["buyer"], "ra")),
          threading.Thread(target=attempt, args=(q_b, world.ids["buyer2"], "rb"))]
    [t.start() for t in ts]; [t.join() for t in ts]

    assert sorted(results) == ["InsufficientInventory", "ok"]
    assert q1("SELECT COUNT(*) AS n FROM serial_allocations")["n"] == 1
    assert q1("SELECT available_t FROM listings WHERE id = %s", (lid,))["available_t"] == 0


def test_many_concurrent_orders_never_share_a_serial(world):
    org = world.ids["buyer"]
    with tx() as conn:
        quotes = [market.create_quote(conn, org, world.ids["rice"]["listing_id"], 3) for _ in range(8)]
    errors, barrier = [], threading.Barrier(8)

    def go(i):
        barrier.wait()
        try:
            with tx() as conn:
                market.create_order(conn, quotes[i]["quote_id"], org, "X", None, f"c{i}")
        except Exception as e:                                   # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors
    with tx() as conn:
        rows = all_(conn, "SELECT serial_from, serial_to FROM serial_allocations ORDER BY serial_from")
    assert len(rows) == 8 and len({r["serial_from"] for r in rows}) == 8
    ends = [r["serial_to"] for r in rows]
    starts = [r["serial_from"] for r in rows]
    assert all(e < s for e, s in zip(ends, starts[1:]))          # ranges strictly ascending, no overlap


# ------------------------------------------------------------ reconciliation
def test_reconciliation_balanced_after_trading_and_flags_drift(world):
    o1, _ = place_order(world, "rice", 2)
    o2, _ = place_order(world, "forest", 10)
    settlement.settle(o1["id"], world.ctx)
    settlement.settle(o2["id"], world.ctx)
    with tx() as conn:
        out = reconcile.run(conn, world.ctx)
    assert out["status"] == "balanced" and out["mismatch_count"] == 0
    assert out["merkle_root"] and len(out["merkle_root"]) == 66

    # someone retires serials directly at the registry, bypassing the platform
    world.registry.retire("MOCK-GS-CUSTODY-1", "DEMO-GS3785-2022-000100", "DEMO-GS3785-2022-000100", "Rogue", "x", "rogue-1")
    with tx() as conn:
        out = reconcile.run(conn, world.ctx)
    assert out["status"] != "balanced" and out["mismatch_count"] >= 1


def test_trial_balance_zero_after_mixed_outcomes(world):
    world.registry.fail_next("reject")
    a, _ = place_order(world, "rice", 1)
    b, _ = place_order(world, "rice", 2)
    c, _ = place_order(world, "forest", 4)
    for o in (a, b, c):
        settlement.settle(o["id"], world.ctx)
    assert sum(r["net_debit"] for r in trial().values()) == 0


# ------------------------------------------------------------ country policy
def _set_policy(cc, **cols):
    sets = ", ".join(f"{k} = %s" for k in cols)
    with tx() as conn:
        conn.execute(f"UPDATE country_policy SET {sets} WHERE country_code = %s", (*cols.values(), cc))


def test_blocked_buyer_country_is_rejected(world):
    with tx() as conn:
        conn.execute("UPDATE organizations SET country_code = 'IN' WHERE id = %s", (world.ids["buyer"],))
    with pytest.raises(market.Invalid, match="may not purchase"):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], 1)


def test_missing_policy_fails_closed(world):
    with tx() as conn:
        conn.execute("UPDATE organizations SET country_code = 'FR' WHERE id = %s", (world.ids["buyer"],))
    with pytest.raises(market.Invalid, match="no country policy"):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], 1)


def test_host_country_lane_flag_is_enforced(world):
    _set_policy("PK", sell_retire_first=False)
    with pytest.raises(market.Invalid, match="may not be sold on the retire_first lane"):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], 1)


def test_authorization_required_but_missing_is_rejected(world):
    _set_policy("PK", authorization_required=True)
    with pytest.raises(market.Invalid, match="authorization"):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], 1)
    _set_policy("PK", authorization_ref="SANDBOX-LOA-001")
    with tx() as conn:
        assert market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], 1)["qty_t"] == 1
