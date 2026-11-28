"""Council rules: expiry, stranded notice, refund batch, top-up, receipts, shares never exceed the retirement."""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import psycopg
import pytest

from carbonstack import config, market, programme
from carbonstack.db import all_, tx
from tests.conftest import q1, trial
from tests.test_programme import held, pledge, prog  # noqa: F401  (fixtures/helpers)


def later(days):
    return datetime.now(timezone.utc) + timedelta(days=days, minutes=1)


def test_terms_are_required(world):
    with tx() as conn:
        with pytest.raises(market.Invalid):
            programme.create_programme(conn, world.ids["buyer"], "No terms")
        with pytest.raises(market.Invalid):
            programme.create_programme(conn, world.ids["buyer"], "Bad window", accept_terms=True, window_days=3)


def test_pledge_carries_its_expiry_date(world, prog):
    r = pledge(world, prog, D("0.3"))["pledge"]
    days = (r["expires_at"] - r["created_at"]).days
    assert days == config.PLEDGE_WINDOW_DAYS


def test_unmatched_pledge_is_refunded_at_expiry_and_ledger_clears(world, prog):
    p = pledge(world, prog, D("0.3"))["pledge"]
    assert held() == p["total_usd"]
    rep = programme.sweep(world.ctx, later(91))
    assert len(rep["refund_batches"]) == 1 and rep["refund_batches"][0]["pledges"] == 1
    row = q1("SELECT * FROM programme_pledges")
    assert row["status"] == "refunded" and row["refund_batch_id"] and row["refunded_at"]
    assert held() == 0
    assert sum(r["net_debit"] for r in trial().values()) == 0
    assert q1("SELECT COUNT(*) AS n FROM orders")["n"] == 0                  # nothing was ever retired
    batch = q1("SELECT * FROM programme_refunds")
    assert batch["amount_usd"] == p["total_usd"] and batch["settlement_ref"].startswith("sandbox-settlement-")
    detail = q1("SELECT detail FROM programme_notices WHERE kind = 'refund_batch'")["detail"]
    assert detail["pledges"][0]["pledger_ref"] == "cust-1"                   # per-customer ledger for the sponsor


def test_stranded_flag_and_notice_at_day_60_then_no_double_notice(world, prog):
    pledge(world, prog, D("0.3"))
    r1 = programme.sweep(world.ctx, later(30))
    assert r1["stranded_flagged"] == 0
    r2 = programme.sweep(world.ctx, later(61))
    assert r2["stranded_flagged"] == 1 and not r2["refund_batches"]
    assert q1("SELECT stranded_at FROM programme_pledges")["stranded_at"] is not None
    n = q1("SELECT detail FROM programme_notices WHERE kind = 'stranded'")["detail"][0]
    assert D(n["pledged_t"]) == D("0.3") and D(n["needed_for_next_tonne_t"]) == D("0.7")
    programme.sweep(world.ctx, later(62))
    assert q1("SELECT COUNT(*) AS n FROM programme_notices WHERE kind = 'stranded'")["n"] == 1


def test_sweep_covers_before_it_refunds(world, prog):
    # Two pledges add to 1 t but were never covered (simulate by pledging directly, no cover step).
    with tx() as conn:
        for ref, q in (("a", D("0.5")), ("b", D("0.5"))):
            programme.pledge(conn, world.ids["buyer"], prog["id"], world.ids["rice"]["listing_id"], ref, ref.upper(), q, uuid.uuid4().hex)
    rep = programme.sweep(world.ctx, later(95))
    assert len(rep["covered_orders"]) == 1 and not rep["refund_batches"]
    assert q1("SELECT COUNT(*) AS n FROM programme_pledges WHERE status = 'covered'")["n"] == 2


def test_topup_completes_the_tonne_in_the_sponsors_name(world, prog):
    pledge(world, prog, D("0.3"))
    res = programme.topup(world.ctx, world.ids["buyer"], prog["id"], world.ids["rice"]["listing_id"], uuid.uuid4().hex)
    assert res["gap_t"] == D("0.7") and res["cover"]["covered"]
    assert res["cover"]["settlement"]["status"] == "released"
    with tx() as conn:
        rows = all_(conn, "SELECT pledger_ref, qty_t FROM programme_pledges ORDER BY created_at")
    assert [r["pledger_ref"] for r in rows] == ["cust-1", "SPONSOR-TOPUP"]
    assert held() == 0
    with pytest.raises(market.Invalid):                                      # nothing left to fund
        programme.topup(world.ctx, world.ids["buyer"], prog["id"], world.ids["rice"]["listing_id"], uuid.uuid4().hex)


def test_receipt_wording_and_public_verify_has_no_customer_names(world, prog):
    pledge(world, prog, D("0.5"), "cust-1", name="Aisha Khan")
    b = pledge(world, prog, D("0.5"), "cust-2", name="Bilal Ahmed")
    pid = b["pledge"]["id"]
    with tx() as conn:
        v = programme.verify(conn, pid)
    assert v["claim_holder"] == "Demo Buyer GmbH" and v["registry_retirement_ref"]
    assert v["shares_total_t"] == v["retired_t"] == 1 and v["within_retirement"] and v["fully_allocated"]
    assert "Aisha" not in str(v) and "Bilal" not in str(v)
    with tx() as conn:
        with pytest.raises(market.NotFound):
            programme.verify(conn, uuid.uuid4())


def test_database_refuses_shares_beyond_the_retirement(world, prog):
    pledge(world, prog, D("0.5"), "cust-1")
    pledge(world, prog, D("0.5"), "cust-2")
    oid = q1("SELECT order_id FROM programme_pledges LIMIT 1")["order_id"]
    with pytest.raises(psycopg.errors.Error):
        with tx() as conn:
            conn.execute("""INSERT INTO programme_pledges (id, programme_id, listing_id, pledger_ref, pledger_name, qty_t, unit_price_usd,
                            buyer_fee_usd, total_usd, idempotency_key, expires_at, order_id, status)
                            SELECT gen_random_uuid(), programme_id, listing_id, 'x', 'X', 0.01, unit_price_usd, 0, 1, %s,
                                   now() + interval '1 day', %s, 'pledged' FROM programme_pledges LIMIT 1""", (uuid.uuid4().hex, oid))


def test_refund_requires_a_batch(world, prog):
    pledge(world, prog, D("0.3"))
    with pytest.raises(psycopg.errors.CheckViolation):
        with tx() as conn:
            conn.execute("UPDATE programme_pledges SET status = 'refunded'")


